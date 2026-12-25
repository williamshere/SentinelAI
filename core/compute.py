"""Bounded compute workers. No Qt imports; failures are explicit JSON messages."""

import hashlib
import json
import os
import re
import sys
import time


def emit(**data):
    payload = json.dumps(data)
    output = os.environ.get("SENTINEL_COMPUTE_OUTPUT")
    if output:
        # Windowed PyInstaller executables have no sys.stdout on Windows.
        try:
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(payload + "\n")
            return
        except OSError:
            pass
    print(payload, flush=True)


def cpu_step():
    # Real SHA-256 throughput with a known-answer integrity check on each batch.
    block = b"a" * 1_000_000
    expected = "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"

    def step():
        if hashlib.sha256(block).hexdigest() != expected:
            raise RuntimeError("CPU SHA-256 integrity check failed")
        return len(block) / 1e6

    return step, "SHA-256", "MB/s"


def _normalize_gpu_name(name: str) -> str:
    text = str(name or "").lower()
    text = re.sub(r"\((r|tm)\)", " ", text)
    for token in (
        "nvidia",
        "amd",
        "intel",
        "corporation",
        "corp",
        "graphics",
        "gpu",
        "laptop",
    ):
        text = re.sub(rf"\b{token}\b", " ", text)
    return re.sub(r"[^a-z0-9]+", "", text)


def _match_gpu_device(devices, monitored_name: str):
    if not monitored_name or not monitored_name.strip():
        return devices[0]
    target = _normalize_gpu_name(monitored_name)
    if target:
        exact = [d for d in devices if _normalize_gpu_name(d.name) == target]
        if len(exact) == 1:
            return exact[0]
        partial = [
            d
            for d in devices
            if (cand := _normalize_gpu_name(d.name))
            and (target in cand or cand in target)
        ]
        if len(partial) == 1:
            return partial[0]
    if len(devices) == 1:
        return devices[0]
    raise RuntimeError(
        "Cannot uniquely match the OpenCL device "
        "to the monitored GPU; test was not started"
    )


def _release_cl(*objs):
    for obj in objs:
        if obj is not None and hasattr(obj, "release"):
            try:
                obj.release()
            except Exception:
                pass


def gpu_step():
    try:
        import numpy as np
        import pyopencl as cl
    except ImportError as exc:
        raise RuntimeError(
            (
                "GPU compute needs the optional gpu extra (pip "
                "install '.[gpu]') and an OpenCL GPU driver"
            )
        ) from exc
    try:
        platforms = cl.get_platforms()
    except cl.LogicError as exc:
        raise RuntimeError(f"OpenCL platform query failed: {exc}") from exc
    devices = []
    for platform in platforms:
        try:
            devices.extend(platform.get_devices(device_type=cl.device_type.GPU))
        except cl.LogicError:
            # CPU-only or non-GPU OpenCL ICDs raise DEVICE_NOT_FOUND when queried for
            # GPU devices.
            continue
    if not devices:
        raise RuntimeError(
            "No OpenCL GPU found; CPU OpenCL devices are not used as a GPU fallback"
        )
    monitored_name = os.environ.get("SENTINEL_GPU_NAME", "")
    device = _match_gpu_device(devices, monitored_name)

    context = queue = src = dst = None
    try:
        context = cl.Context([device])
        queue = cl.CommandQueue(context)
        # 8 MiB of bounded GPU buffers; deterministic uint arithmetic is checked in
        # full.
        source = np.arange(1 << 20, dtype=np.uint32)
        result = np.empty_like(source)
        expected = source.copy()
        for _ in range(128):
            expected = expected * np.uint32(1664525) + np.uint32(1013904223)
        flags = cl.mem_flags
        src = cl.Buffer(context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=source)
        dst = cl.Buffer(context, flags.WRITE_ONLY, result.nbytes)
        program = cl.Program(
            context,
            """
            __kernel void verify(__global const uint *src, __global uint *dst) {
                size_t i = get_global_id(0);
                uint x = src[i];
                for (int j = 0; j < 128; ++j) x = x * 1664525u + 1013904223u;
                dst[i] = x;
            }
        """,
        ).build()
        kernel = cl.Kernel(program, "verify")
    except Exception:
        _release_cl(src, dst, queue, context)
        raise

    def step():
        kernel(queue, source.shape, None, src, dst)
        cl.enqueue_copy(queue, result, dst).wait()
        if not np.array_equal(result, expected):
            raise RuntimeError("GPU integer compute integrity check failed")
        return source.size * 128 / 1e6

    def cleanup():
        _release_cl(src, dst, queue, context)

    step.close = cleanup
    return step, str(device.name).strip(), "M iterations/s"


def run_worker(kind, seconds, load):
    step = None
    try:
        if isinstance(seconds, bool) or isinstance(load, bool):
            raise ValueError("Invalid workload parameters")
        try:
            seconds = int(seconds)
            load = int(load)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid workload parameters") from exc
        if (
            kind not in ("cpu", "gpu")
            or not 1 <= seconds <= 300
            or not 10 <= load <= 100
        ):
            raise ValueError("Invalid workload parameters")

        step, device, unit = cpu_step() if kind == "cpu" else gpu_step()
        emit(event="ready", device=device, unit=unit)
        start = last = time.monotonic()
        work = 0.0
        duty_seconds = 0.05 * load / 100
        while True:
            cycle = time.monotonic()
            while True:
                work += step()
                if time.monotonic() - cycle >= duty_seconds:
                    break
            time.sleep(max(0, 0.05 - (time.monotonic() - cycle)))
            now = time.monotonic()
            if now - last >= 0.5:
                emit(
                    event="progress",
                    rate=round(work / max(now - start, 0.001), 2),
                    unit=unit,
                )
                last = now
            if now - start >= seconds:
                break
        if work <= 0.0:
            raise RuntimeError("Compute worker completed zero work")
        emit(
            event="complete",
            rate=round(work / max(time.monotonic() - start, 0.001), 2),
            unit=unit,
        )
        return 0
    except Exception as exc:
        emit(event="error", message=str(exc))
        return 1
    finally:
        close = getattr(step, "close", None)
        if callable(close):
            close()


def _main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 3:
        emit(
            event="error",
            message="Invalid workload arguments: expected <kind> <seconds> <load>",
        )
        return 1
    return run_worker(args[0], args[1], args[2])


if __name__ == "__main__":
    sys.exit(_main())
