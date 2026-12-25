"""
tests/test_database.py - Verification for SQLite database operations.
Validates WAL mode, telemetry persistence including CPU/GPU thermals & wattage,
alert journaling, retention pruning, and non-destructive schema migrations.
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.manager import DatabaseManager  # noqa: E402


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_sentinel.db"
        self.db = DatabaseManager(db_path=self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_database_initialization(self):
        self.assertTrue(self.db.db_path.exists())
        with self.db._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA journal_mode;")
            mode = cursor.fetchone()[0]
            self.assertEqual(mode.lower(), "wal")

    def test_insert_and_fetch_snapshot_with_cpu_thermal_and_power(self):
        sample_metrics = {
            "cpu": {
                "usage": 18.5,
                "frequency": 4800.0,
                "temperature": 47.5,
                "power_watts": 62.0,
            },
            "ram": {"percent": 42.0, "used": 14 * (1024**3)},
            "disk": {"percent": 35.0},
            "gpu": {
                "available": True,
                "usage": 32.0,
                "temperature": 55.0,
                "power_watts": 115.0,
                "vram_used": 4 * (1024**3),
            },
        }

        row_id = self.db.insert_snapshot(sample_metrics)
        self.assertGreater(row_id, 0)

        recent = self.db.get_recent_metrics(minutes=10)
        self.assertEqual(len(recent), 1)
        row = recent[0]
        self.assertEqual(row["cpu_usage"], 18.5)
        self.assertEqual(row["cpu_freq"], 4800.0)
        self.assertEqual(row["cpu_temp"], 47.5)
        self.assertEqual(row["cpu_power_watts"], 62.0)
        self.assertEqual(row["gpu_temp"], 55.0)
        self.assertEqual(row["gpu_power_watts"], 115.0)

    def test_insert_and_fetch_alert(self):
        alert_id = self.db.insert_alert("cpu_high", "warning", "High CPU usage: 82.5%")
        self.assertGreater(alert_id, 0)

        alerts = self.db.get_recent_alerts(limit=5)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["alert_key"], "cpu_high")
        self.assertEqual(alerts[0]["severity"], "warning")
        self.assertIn("High CPU usage", alerts[0]["message"])

    def test_prune_old_records(self):
        with self.db._get_connection() as conn:
            conn.execute(
                "INSERT INTO telemetry_snapshots (timestamp, cpu_usage, "
                "ram_percent, ram_used_gb, disk_percent) "
                "VALUES (datetime('now', '-10 days'), 15.0, 40.0, 8.0, 30.0);"
            )
            conn.execute(
                "INSERT INTO system_alerts (timestamp, alert_key, severity, message) "
                "VALUES (datetime('now', '-10 days'), "
                "'old_key', 'warning', 'Old alert');"
            )
            conn.commit()
        self.db.insert_snapshot(
            {
                "cpu": {"usage": 20.0},
                "ram": {"percent": 50.0, "used": 8 * (1024**3)},
                "disk": {"percent": 35.0},
            }
        )
        self.db.insert_alert("recent_key", "info", "Recent alert")

        deleted_snapshots, deleted_alerts = self.db.prune_old_records(retention_days=7)
        self.assertEqual(deleted_snapshots, 1)
        self.assertEqual(deleted_alerts, 1)
        self.assertEqual(len(self.db.get_recent_metrics(minutes=60)), 1)
        alerts = self.db.get_recent_alerts(limit=10)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["alert_key"], "recent_key")

    def test_synchronous_normal_pragma_on_connection(self):
        with self.db._get_connection() as conn:
            sync_mode = conn.execute("PRAGMA synchronous;").fetchone()[0]
            # SQLite NORMAL = 1
            self.assertEqual(sync_mode, 1)

    def test_corrupt_db_recovery_quarantines_db_and_sidecars(self):
        from unittest.mock import patch as _patch

        with tempfile.TemporaryDirectory() as tmp:
            bad_db = Path(tmp) / "corrupt.db"
            bad_db.write_bytes(b"not a valid sqlite database")
            wal = Path(f"{bad_db}-wal")
            shm = Path(f"{bad_db}-shm")
            wal.write_bytes(b"stale wal bytes")
            shm.write_bytes(b"stale shm bytes")

            recovered = DatabaseManager(db_path=bad_db)
            self.assertTrue(bad_db.exists())
            self.assertFalse(wal.exists())
            self.assertFalse(shm.exists())
            quarantined = list(Path(tmp).glob("corrupt.db.corrupt.*"))
            self.assertTrue(
                any(not p.name.endswith(("-wal", "-shm")) for p in quarantined)
            )
            self.assertGreater(recovered.insert_alert("recovered", "info", "ok"), 0)

        with tempfile.TemporaryDirectory() as tmp2:
            wal_db = Path(tmp2) / "wal_corrupt.db"
            wal_db.write_bytes(b"corrupt")
            Path(f"{wal_db}-wal").write_bytes(b"stale wal")
            Path(f"{wal_db}-shm").write_bytes(b"stale shm")

            orig_create = DatabaseManager._create_schema
            calls = {"n": 0}

            def fail_first_create(self_db):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise sqlite3.DatabaseError("database disk image is malformed")
                return orig_create(self_db)

            with _patch.object(DatabaseManager, "_create_schema", fail_first_create):
                DatabaseManager(db_path=wal_db)

            quarantined2 = list(Path(tmp2).glob("wal_corrupt.db.corrupt.*"))
            self.assertTrue(
                any(not p.name.endswith(("-wal", "-shm")) for p in quarantined2)
            )
            self.assertTrue(any(p.name.endswith("-wal") for p in quarantined2))
            self.assertTrue(any(p.name.endswith("-shm") for p in quarantined2))

    def test_insert_snapshot_handles_none_and_unavailable_gpu(self):
        row_id = self.db.insert_snapshot(
            {
                "cpu": {
                    "usage": None,
                    "frequency": None,
                    "temperature": 0.0,
                    "temp_available": False,
                    "power_watts": None,
                },
                "ram": {"percent": None, "used": None},
                "disk": {"percent": None},
                "gpu": {
                    "available": False,
                    "usage": 99.0,
                    "temperature": 77.0,
                    "power_watts": 250.0,
                    "vram_used": 8 * (1024**3),
                },
            }
        )
        self.assertGreater(row_id, 0)
        with self.db._get_connection() as conn:
            row = dict(
                conn.execute(
                    "SELECT * FROM telemetry_snapshots WHERE id = ?;", (row_id,)
                ).fetchone()
            )
        self.assertEqual(row["cpu_usage"], 0.0)
        self.assertIsNone(row["cpu_freq"])
        self.assertIsNone(row["cpu_temp"])
        self.assertIsNone(row["cpu_power_watts"])
        self.assertEqual(row["ram_percent"], 0.0)
        self.assertEqual(row["ram_used_gb"], 0.0)
        self.assertEqual(row["disk_percent"], 0.0)
        self.assertIsNone(row["gpu_usage"])
        self.assertIsNone(row["gpu_temp"])
        self.assertIsNone(row["gpu_power_watts"])
        self.assertEqual(row["gpu_vram_used_gb"], 0.0)

    def test_tie_breaking_orders_by_id_desc(self):
        with self.db._get_connection() as conn:
            for key in ("first", "second", "third"):
                conn.execute(
                    "INSERT INTO system_alerts (timestamp, "
                    "alert_key, severity, message) "
                    "VALUES ('2026-01-01 12:00:00', ?, 'info', 'msg');",
                    (key,),
                )
            conn.commit()
        alerts = self.db.get_recent_alerts(limit=3)
        self.assertEqual([a["alert_key"] for a in alerts], ["third", "second", "first"])

    def test_schema_migration_idempotent(self):
        (
            "Simulate older database schema without cpu_temp and verify "
            "non-destructive migration."
        )
        legacy_dir = tempfile.TemporaryDirectory()
        legacy_db_path = Path(legacy_dir.name) / "legacy_sentinel.db"

        # Create legacy table without cpu_temp and cpu_power_watts
        conn = sqlite3.connect(str(legacy_db_path))
        conn.execute("""
            CREATE TABLE telemetry_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                cpu_usage REAL NOT NULL,
                cpu_freq REAL,
                ram_percent REAL NOT NULL,
                ram_used_gb REAL NOT NULL,
                disk_percent REAL NOT NULL,
                gpu_usage REAL,
                gpu_temp REAL,
                gpu_power_watts REAL,
                gpu_vram_used_gb REAL
            );
        """)
        conn.execute(
            (
                "\n"
                "            INSERT INTO telemetry_snapshots (\n"
                "                timestamp, cpu_usage, cpu_freq, ram_percent, "
                "ram_used_gb, disk_percent,\n"
                "                gpu_usage, gpu_temp, "
                "gpu_power_watts, gpu_vram_used_gb\n"
                "            ) VALUES (CURRENT_TIMESTAMP, 25.0, 4200.0, 40.0, 12.0, "
                "30.0, 10.0, 45.0, 80.0, 2.0);\n"
                "        "
            )
        )
        conn.commit()
        conn.close()

        # Instantiate DatabaseManager on legacy database
        migrated_db = DatabaseManager(db_path=legacy_db_path)

        with migrated_db._get_connection() as c:
            cursor = c.cursor()
            cursor.execute("PRAGMA table_info(telemetry_snapshots);")
            cols = {r["name"] for r in cursor.fetchall()}
            self.assertIn("cpu_temp", cols)
            self.assertIn("cpu_power_watts", cols)

            # Ensure existing row preserved
            cursor.execute("SELECT cpu_usage, cpu_temp FROM telemetry_snapshots;")
            row = cursor.fetchone()
            self.assertEqual(row["cpu_usage"], 25.0)
            self.assertIsNone(
                row["cpu_temp"]
            )  # None for legacy rows prior to migration

        legacy_dir.cleanup()


if __name__ == "__main__":
    unittest.main()

