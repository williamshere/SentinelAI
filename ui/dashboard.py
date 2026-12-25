"""
ui/dashboard.py - Sentinel AI Security & Telemetry Dashboard.
Refactored with flat QPushButton navigation, weighted PC Health Score,
CPU temp/wattage monitoring, and Automated Event-Driven AI Diagnostics.
"""

import csv
import math
import os
import sys
import time
import threading
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

# 1. Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 2. Qt and standard imports
from PySide6.QtCore import QThread, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap  # noqa: E402

try:
    from shiboken6 import isValid
except ImportError:

    def isValid(obj) -> bool:
        return obj is not None


from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QMenu,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    from config import (
        ALERT_DEBOUNCE_SECONDS,
        AUTO_DIAGNOSTICS_ENABLED,
        AUTO_DIAG_COOLDOWN_SECONDS,
        CHAT_WATCHDOG_SECONDS,
        DATABASE_PATH,
        DB_LOG_INTERVAL_MS,
        THRESHOLDS,
        UI_REFRESH_INTERVAL_MS,
    )
except ImportError:
    DATABASE_PATH = Path("database") / "sentinel.db"
    UI_REFRESH_INTERVAL_MS = 2000
    DB_LOG_INTERVAL_MS = 30000
    ALERT_DEBOUNCE_SECONDS = 60
    AUTO_DIAGNOSTICS_ENABLED = False
    AUTO_DIAG_COOLDOWN_SECONDS = 90
    CHAT_WATCHDOG_SECONDS = 60
    THRESHOLDS = {
        "cpu_high": 80.0,
        "cpu_critical": 90.0,
        "ram_high": 80.0,
        "ram_critical": 90.0,
        "disk_high": 85.0,
        "disk_critical": 92.0,
        "gpu_temp_high": 75.0,
        "gpu_temp_critical": 85.0,
        "cpu_temp_high": 80.0,
        "cpu_temp_critical": 90.0,
        "gpu_usage_high": 90.0,
    }

from ai.analyzer import DiagnosticsWorker  # noqa: E402
from ai.chat_engine import ChatEngine, ChatWorker  # noqa: E402

try:
    from core.driver_manager import DriverManager
except ImportError:

    class DriverManager:
        def scan_drivers(self):
            return []

        def scan_for_hardware_changes(self):
            return True, "Scan ok"

        def launch_device_manager(self):
            return False


try:
    from ai.predictive import PredictiveEngine
except ImportError:

    class PredictiveEngine:
        def __init__(self, *args, **kwargs):
            pass

        def evaluate_system(self, *args, **kwargs):
            class Dummy:
                cooling_efficiency_percent = 95.0
                cpu_thermal_resistance = 0.22
                cpu_health_status = "Optimal"
                gpu_hotspot_delta = 12.0
                gpu_contact_status = "Optimal Contact"
                ssd_health_percent = None
                ssd_estimated_years_remaining = None
                ssd_wear_status = "SMART unavailable"
                predictive_advisory = "Nominal operations."

            return Dummy()


try:
    from sensors.storage_health import get_storage_health
except ImportError:
    try:
        from sensors import get_storage_health
    except ImportError:

        def get_storage_health(*args, **kwargs):
            return {
                "model": "Storage SMART unavailable",
                "media_type": "Unknown",
                "health_percent": None,
                "wear_percent": None,
                "tbw_terabytes": None,
                "temperature_c": None,
                "available": False,
                "source": "unavailable",
            }


from ai.health import calculate_health_score  # noqa: E402
from database.manager import DatabaseManager  # noqa: E402

try:
    from core.autostart import is_autostart_enabled, toggle_autostart
    from core.game_mode import GameModeManager
except ImportError:

    def is_autostart_enabled():
        return False

    def toggle_autostart(*args, **kwargs):
        return False, False, "Auto-start unavailable"

    class GameModeManager:
        def __init__(self, *args, **kwargs):
            self.is_active = False
            self.current_game = None

        def poll_detection(self, *args, **kwargs):
            return False

        def sample_telemetry(self, *args, **kwargs):
            pass

        def toggle_manual_mode(self):
            return False, "Game Mode unavailable"


from sensors.cpu import get_cpu_info, is_admin  # noqa: E402
from sensors.disk import get_disk_info  # noqa: E402
from sensors.gpu import get_gpu_info  # noqa: E402
from sensors.ram import get_ram_info  # noqa: E402
from ui.alert_manager import AlertManager, AlertState  # noqa: E402
from core.settings import load_settings  # noqa: E402
from ui.preferences import PreferencesWidget  # noqa: E402
from ui.stress_lab import StressLab  # noqa: E402
from database.manager import HISTORY_METRIC_COLUMNS  # noqa: E402
from ui.chart_widget import HistoryChartWidget, TelemetryChartWidget  # noqa: E402


def _num(mapping: dict, key: str, default: float = 0.0) -> float:
    (
        "Safely extract a finite float from a telemetry dict, falling back on None or "
        "NaN/inf."
    )
    val = mapping.get(key)
    if val is None:
        return default
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _capped_insert(
    list_widget: QListWidget, item: QListWidgetItem, max_count: int = 100
):
    "Appends item at top while purging items beyond max_count to prevent memory leaks."
    list_widget.insertItem(0, item)
    while list_widget.count() > max_count:
        old = list_widget.takeItem(list_widget.count() - 1)
        del old


def make_list_item(text: str, severity: str = "info") -> QListWidgetItem:
    item = QListWidgetItem(text)
    if severity == "critical":
        item.setForeground(QColor("#fca5a5"))
        item.setBackground(QColor(55, 18, 24, 220))
    elif severity == "high":
        item.setForeground(QColor("#fde047"))
        item.setBackground(QColor(55, 38, 8, 220))
    elif severity == "warning":
        item.setForeground(QColor("#fed7aa"))
        item.setBackground(QColor(55, 28, 12, 220))
    else:
        item.setForeground(QColor("#93c5fd"))
        item.setBackground(QColor(15, 23, 42, 180))
    return item


class MetricCard(QFrame):
    def __init__(
        self,
        title: str,
        icon: str,
        with_progress: bool = True,
        with_secondary_progress: bool = False,
    ):
        super().__init__()
        self.setObjectName("metricCard")
        self.setStyleSheet("""
            #metricCard {
                background-color: #1c1c1e;
                border: 1px solid #2c2c2e;
                border-radius: 12px;
                padding: 12px;
            }
            QLabel { color: #f2f2f7; }
        """)
        self.layout = QVBoxLayout(self)
        self.title_label = QLabel(f"{icon} {title}")
        self.title_label.setStyleSheet(
            "font-size: 16px; font-weight: 600; color: #f2f2f7;"
        )
        self.value_label = QLabel("Loading...")
        self.value_label.setStyleSheet(
            "font-size: 13px; color: #8e8e93; white-space: pre;"
        )
        self.layout.addWidget(self.title_label)
        self.layout.addWidget(self.value_label)

        self.progress = None
        if with_progress:
            self.progress = QProgressBar(self)
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setTextVisible(True)
            self.progress.setStyleSheet("""
                QProgressBar {
                    background-color: #0c0c0c;
                    color: #f2f2f7;
                    border: none;
                    height: 14px;
                    border-radius: 7px;
                    text-align: center;
                    font-size: 11px;
                }
                QProgressBar::chunk {
                    background-color: #0a84ff;
                    border-radius: 7px;
                }
            """)
            self.layout.addWidget(self.progress)

        self.secondary_progress = None
        if with_secondary_progress:
            self.secondary_progress = QProgressBar(self)
            self.secondary_progress.setRange(0, 100)
            self.secondary_progress.setValue(0)
            self.secondary_progress.setTextVisible(True)
            self.secondary_progress.setStyleSheet("""
                QProgressBar {
                    background-color: #0c0c0c;
                    color: #f2f2f7;
                    border: none;
                    height: 14px;
                    border-radius: 7px;
                    text-align: center;
                    font-size: 11px;
                }
                QProgressBar::chunk {
                    background-color: #ff9f0a;
                    border-radius: 7px;
                }
            """)
            self.layout.addWidget(self.secondary_progress)

    def set_value(
        self,
        text: str,
        percent: float | None = None,
        secondary_percent: float | None = None,
    ):
        self.value_label.setText(text)
        if self.progress is not None and percent is not None:
            try:
                val = max(0, min(100, int(percent)))
                self.progress.setValue(val)
                self.progress.setFormat(f"Usage: {val}%")
            except Exception:
                pass
        if self.secondary_progress is not None and secondary_percent is not None:
            try:
                val = max(0, min(100, int(secondary_percent)))
                self.secondary_progress.setValue(val)
                self.secondary_progress.setFormat(f"Temp: {val}°C")
            except Exception:
                pass


class TelemetryWorker(QThread):
    """Background worker collecting telemetry without stalling the Qt UI thread."""

    metrics_ready = Signal(dict)

    def __init__(self, db_manager: DatabaseManager):
        super().__init__()
        self.db_manager = db_manager
        self.poll_interval = UI_REFRESH_INTERVAL_MS / 1000.0
        self.db_interval = DB_LOG_INTERVAL_MS / 1000.0
        self._stop_event = threading.Event()

    def run(self):
        last_db_write = None
        last_storage = 0.0
        storage = {"available": False}
        storage_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="storage-health"
        )
        storage_future = None
        try:
            while not self._stop_event.is_set():
                now = time.monotonic()

                def read_sensor(reader):
                    try:
                        return reader()
                    except Exception as exc:
                        return {"available": False, "error": str(exc)}

                cpu = read_sensor(get_cpu_info)
                ram = read_sensor(get_ram_info)
                disk = read_sensor(get_disk_info)
                gpu = read_sensor(get_gpu_info)
                from sensors.network import get_network_info
                from sensors.processes import get_process_info

                net = read_sensor(get_network_info)
                processes = read_sensor(get_process_info)

                if storage_future is None and (
                    now - last_storage >= 120 or not last_storage
                ):
                    storage_future = storage_executor.submit(get_storage_health, "C:")
                if storage_future is not None and storage_future.done():
                    try:
                        storage = storage_future.result()
                    except Exception as exc:
                        storage = {"available": False, "error": str(exc)}
                    storage_future = None
                    last_storage = now

                payload = {
                    "storage_health": storage,
                    "cpu": cpu,
                    "ram": ram,
                    "disk": disk,
                    "gpu": gpu,
                    "network": net,
                    "processes": processes,
                    "timestamp": datetime.now(),
                }
                self.metrics_ready.emit(payload)

                if last_db_write is None or now - last_db_write >= self.db_interval:
                    try:
                        self.db_manager.insert_snapshot(payload)
                        last_db_write = now
                    except Exception:
                        pass

                self._stop_event.wait(self.poll_interval)
        finally:
            storage_executor.shutdown(wait=False, cancel_futures=True)

    def stop(self):
        self._stop_event.set()
        self.wait(3000)


class ActionWorker(QThread):
    result_ready = Signal(object)

    def __init__(self, action, parent):
        super().__init__(parent)
        self.action = action

    def run(self):
        try:
            self.result_ready.emit(self.action())
        except Exception as exc:
            self.result_ready.emit((False, str(exc)))


class SentinelDashboard(QMainWindow):
    def __init__(self):
        super().__init__()
        # Set process priority to BELOW_NORMAL on Windows to protect gaming performance
        try:
            import psutil
            import os

            if os.name == "nt":
                psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass
        self.setWindowTitle("Sentinel AI Security Dashboard")
        self.resize(1400, 920)
        self.setStyleSheet("background-color: #08111e; color: #eaf1ff;")

        self._actions = []
        self.preferences = load_settings()
        THRESHOLDS.update(self.preferences["thresholds"])

        # Initialize Database and Alert Managers
        self.db_manager = DatabaseManager()
        self._is_quitting = False
        self._shutdown_started = False
        self._shutdown_deadline = 0.0
        self._tray_notice_shown = False
        self.tray_icon = None
        self.alert_manager = AlertManager(
            hysteresis_delta=3.0,
            debounce_seconds=ALERT_DEBOUNCE_SECONDS,
            notification_callback=self._handle_alert_notification,
        )
        self.predictive_engine = PredictiveEngine(ambient_c=24.0)
        self.chat_engine = ChatEngine()
        self.chat_watchdog = QTimer(self)
        self.chat_watchdog.setSingleShot(True)
        self.chat_watchdog.timeout.connect(self._on_chat_timeout)
        self.chat_worker = None
        self._chat_workers = set()
        self._chat_history_generation = 0
        self._chat_busy = False

        self.driver_manager = DriverManager()
        self._last_storage_health = {
            "model": "Storage SMART unavailable",
            "media_type": "Unknown",
            "health_percent": None,
            "wear_percent": None,
            "tbw_terabytes": None,
            "temperature_c": None,
            "available": False,
            "source": "unavailable",
        }
        self._last_storage_check_time = 0.0
        self.game_mode_mgr = GameModeManager(
            db_manager=self.db_manager,
            alert_manager=self.alert_manager,
            on_game_start_callback=self._on_game_session_started,
            on_game_end_callback=self._on_game_session_ended,
        )

        # State storage
        self.latest_metrics = {}
        self.latest_health = {}
        self.alert_counter = 0
        self.diag_worker = None
        self.last_auto_diag_time = 0.0
        self.sensor_warning_banner = None

        # Central Layout
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Sidebar Navigation with flat custom-styled QPushButton elements
        sidebar = self._create_sidebar()
        main_layout.addWidget(sidebar, 0)

        # 2. Main QStackedWidget Content Area
        self.stack = QStackedWidget(self)
        self.stack.setStyleSheet("background-color: #08111e;")

        # Instantiate View Pages
        self.overview_view = self._create_overview_view()
        self.threats_view = self._create_threats_view()
        self.logs_view = self._create_logs_view()
        self.alerts_view = self._create_alerts_view()
        self.chat_view = self._create_chat_view()
        self.settings_view = self._create_settings_view()
        self.history_view = self._create_history_view()
        self.processes_view = self._create_processes_view()
        self.stress_lab = StressLab(self.preferences)

        self.stack.addWidget(self.overview_view)  # Index 0
        self.stack.addWidget(self.threats_view)  # Index 1
        self.stack.addWidget(self.logs_view)  # Index 2
        self.stack.addWidget(self.alerts_view)  # Index 3
        self.stack.addWidget(self.chat_view)  # Index 4
        self.stack.addWidget(self.settings_view)  # Index 5
        self.stack.addWidget(self.history_view)  # Index 6
        self.stack.addWidget(self.processes_view)  # Index 7

        self.stack.addWidget(self.stress_lab)  # Index 8
        main_layout.addWidget(self.stack, 1)
        self._refresh_backend_badges()

        # Start Telemetry Worker Thread
        self.worker = TelemetryWorker(db_manager=self.db_manager)
        self.worker.poll_interval = self.preferences["refresh_ms"] / 1000
        self.worker.db_interval = self.preferences["snapshot_ms"] / 1000
        self.worker.metrics_ready.connect(self.handle_metrics_update)
        self.stress_lab.active_changed.connect(self._on_stress_active)
        self.worker.start()

        # Initialize System Tray Icon and Windows Toast Notification Bindings
        self._setup_system_tray()

    def _create_sidebar(self) -> QWidget:
        "Constructs interactive sidebar with flat custom-styled QPushButton navigation."
        sidebar = QWidget(self)
        sidebar.setStyleSheet(
            "background-color: #0f172a; border-right: 1px solid #1f2937;"
        )
        sidebar.setFixedWidth(240)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(16, 20, 16, 20)
        sidebar_layout.setSpacing(8)

        # App Brand Title
        title = QLabel("🛡 Sentinel")
        title.setStyleSheet(
            "font-size: 24px; font-weight: bold; color: #f8fafc; padding-bottom: 4px;"
        )
        sidebar_layout.addWidget(title)

        self.conn_status = QLabel("● Telemetry: Active")
        self.conn_status.setStyleSheet(
            "color: #34d399; font-size: 12px; font-weight: 500;"
        )
        sidebar_layout.addWidget(self.conn_status)

        self.alert_count = QLabel("Alerts: 0")
        self.alert_count.setStyleSheet(
            "color: #f9a8d4; font-size: 12px; font-weight: 500;"
        )
        sidebar_layout.addWidget(self.alert_count)

        sidebar_layout.addSpacing(16)

        # Nav Header Label
        nav_header = QLabel("NAVIGATION")
        nav_header.setStyleSheet(
            (
                "font-size: 11px; font-weight: 700; color: "
                "#64748b; letter-spacing: 1px; padding-left: 4px;"
            )
        )
        sidebar_layout.addWidget(nav_header)

        # Navigation Button Stylesheet
        nav_button_style = """
            QPushButton {
                background-color: transparent;
                color: #cbd5e1;
                font-size: 14px;
                font-weight: 500;
                text-align: left;
                padding: 10px 14px;
                border: none;
                border-left: 3px solid transparent;
                border-radius: 8px;
            }
            QPushButton:hover {
                background-color: #1e293b;
                color: #f8fafc;
            }
            QPushButton:checked {
                background-color: #0f2942;
                color: #38bdf8;
                font-weight: 600;
                border-left: 3px solid #0284c7;
                border-top-left-radius: 0px;
                border-bottom-left-radius: 0px;
            }
        """

        # Exclusive Button Group for Single Selection State
        self.nav_button_group = QButtonGroup(self)
        self.nav_button_group.setExclusive(True)

        nav_items = [
            ("📊  Overview", 0),
            ("🛡️  Threats", 1),
            ("📜  Logs", 2),
            ("🚨  Alerts", 3),
            ("💬  Ask Sentinel", 4),
            ("⚙️  Settings", 5),
            ("📈  History", 6),
            ("⚙️  Processes", 7),
            ("⚡  Compute Lab", 8),
        ]

        self.nav_buttons = []
        for text, index in nav_items:
            btn = QPushButton(text, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(nav_button_style)
            self.nav_button_group.addButton(btn, index)
            sidebar_layout.addWidget(btn)
            self.nav_buttons.append(btn)

        self.nav_button_group.idClicked.connect(self._on_navigation_changed)

        if self.nav_buttons:
            self.nav_buttons[0].setChecked(True)

        sidebar_layout.addStretch()

        footer = QLabel("Sentinel Core v2.0")
        footer.setStyleSheet("font-size: 12px; color: #8ba0bd; padding-left: 4px;")
        sidebar_layout.addWidget(footer)

        return sidebar

    def _on_navigation_changed(self, index: int):
        """Switches current visible view in QStackedWidget and ensures button sync."""
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)
            if index in (1, 4):
                self._refresh_backend_badges()
            elif index == 6:
                self._refresh_history()
            elif index == 7:
                self._refresh_process_table(self.latest_metrics.get("processes", {}))
            button = self.nav_button_group.button(index)
            if button and not button.isChecked():
                button.setChecked(True)

    def _refresh_backend_badges(self):
        (
            "Synchronize local AI engine/chat badges "
            "with configured backend and live status."
        )
        if not hasattr(self, "chat_engine"):
            return
        status = self.chat_engine.get_server_status()
        active = status.get("active_backend", "Offline Engine")
        backend = self.chat_engine.backend
        model = self.chat_engine.model
        if hasattr(self, "ai_engine_badge") and isValid(self.ai_engine_badge):
            if active == "Offline Engine":
                self.ai_engine_badge.setText(
                    f"Engine: Heuristic Fallback ({backend}: {model})"
                )
            else:
                self.ai_engine_badge.setText(f"Engine: {active} ({model})")
        if hasattr(self, "chat_backend_badge") and isValid(self.chat_backend_badge):
            if active == "Offline Engine":
                self.chat_backend_badge.setText(
                    f"🟡 Offline Fallback • {backend} ({model})"
                )
                self.chat_backend_badge.setStyleSheet(
                    "font-size: 11px; font-weight: 600; color: "
                    "#fbbf24; background-color: #451a03; "
                    "border: 1px solid #b45309; border-radius: 6px; padding: 6px 12px;"
                )
            else:
                self.chat_backend_badge.setText(
                    f"🟢 Connected: {active} • Local inference"
                )
                self.chat_backend_badge.setStyleSheet(
                    "font-size: 11px; font-weight: 600; color: "
                    "#34d399; background-color: #064e3b; "
                    "border: 1px solid #059669; border-radius: 6px; padding: 6px 12px;"
                )

    def _create_processes_view(self) -> QWidget:
        """View 7: Live per-process CPU and memory usage."""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(12)

        title = QLabel("Process Monitor")
        title.setStyleSheet("font-size: 26px; font-weight: bold; color: #f8fafc;")
        layout.addWidget(title)

        description = QLabel(
            "Top processes by CPU usage. CPU is normalized across logical processors; "
            "memory shows resident RAM. Values refresh every 5 seconds."
        )
        description.setWordWrap(True)
        description.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        layout.addWidget(description)

        self.process_status = QLabel("Waiting for process data…")
        self.process_status.setStyleSheet("font-size: 12px; color: #94a3b8;")
        layout.addWidget(self.process_status)

        self.process_table = QTableWidget(0, 5)
        self.process_table.setHorizontalHeaderLabels(
            ["Process", "PID", "CPU", "Memory", "RAM %"]
        )
        self.process_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.process_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.process_table.setAlternatingRowColors(True)
        self.process_table.verticalHeader().setVisible(False)
        self.process_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        for column in range(1, 5):
            self.process_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        self.process_table.setStyleSheet("""
            QTableWidget {
                background-color: #101828;
                alternate-background-color: #142033;
                color: #eaf1ff;
                gridline-color: #243244;
                border: 1px solid #243244;
                border-radius: 8px;
            }
            QHeaderView::section {
                background-color: #0f172a;
                color: #94a3b8;
                padding: 8px;
                border: none;
                border-bottom: 1px solid #243244;
                font-weight: 600;
            }
        """)
        layout.addWidget(self.process_table, 1)
        return view

    def _refresh_process_table(self, process_data: dict):
        """Render the latest process snapshot when the process view is active."""
        if not hasattr(self, "process_table"):
            return

        processes = process_data.get("processes", [])
        self.process_table.setRowCount(len(processes))
        if not process_data.get("available", False):
            self.process_status.setText(
                "Process telemetry unavailable (psutil is required)."
            )
            return

        self.process_status.setText(
            f"Showing {len(processes)} processes; sorted by CPU usage."
        )
        for row, process in enumerate(processes):
            values = (
                process.get("name", "Unknown"),
                str(process.get("pid", "")),
                f"{process.get('cpu_percent', 0.0):.1f}%",
                f"{process.get('memory_bytes', 0) / (1024**2):.1f} MB",
                f"{process.get('memory_percent', 0.0):.2f}%",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column > 0:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.process_table.setItem(row, column, item)

    def _create_overview_view(self) -> QWidget:
        """View 0: Primary Overview Dashboard with live metrics, charts, and feeds."""
        view = QWidget()
        content_layout = QVBoxLayout(view)
        content_layout.setContentsMargins(24, 20, 24, 20)
        content_layout.setSpacing(14)

        # Top Bar
        top_bar = QHBoxLayout()
        self.header = QLabel("Security Operations Center")
        self.header.setStyleSheet("font-size: 28px; font-weight: bold; color: #f8fafc;")
        top_bar.addWidget(self.header, 1)

        # Dynamic Weighted Health Score Badge
        self.system_health = QLabel("Health: waiting for telemetry")
        self.system_health.setStyleSheet(
            "font-size: 13px; font-weight: 600; color: #34d399; padding-right: 10px;"
        )
        top_bar.addWidget(self.system_health, 0, Qt.AlignRight)
        content_layout.addLayout(top_bar)

        subheader = QLabel(
            "Real-time telemetry, historical trends, and threat activity"
        )
        subheader.setStyleSheet("font-size: 13px; color: #8ba0bd; padding-bottom: 4px;")
        content_layout.addWidget(subheader)

        # Dynamic Sensor Permission Warning Banner with 1-Click Elevation
        self.sensor_warning_banner = QFrame()
        self.sensor_warning_banner.setStyleSheet("""
            QFrame {
                background-color: #451a03;
                border: 1px solid #78350f;
                border-radius: 8px;
                padding: 4px 10px;
            }
        """)
        banner_layout = QHBoxLayout(self.sensor_warning_banner)
        banner_layout.setContentsMargins(6, 4, 6, 4)

        self.sensor_warning_label = QLabel(
            (
                "⚠️ CPU temperature is estimated or unavailable. On Windows, a running "
                "LibreHardwareMonitor instance and administrator access may provide "
                "measurements."
            )
        )
        self.sensor_warning_label.setWordWrap(True)
        self.sensor_warning_label.setStyleSheet(
            "color: #fbbf24; font-size: 12px; font-weight: 600;"
        )
        banner_layout.addWidget(self.sensor_warning_label, 1)

        self.btn_elevate = QPushButton("⚡ Restart as Admin")
        self.btn_elevate.setCursor(Qt.PointingHandCursor)
        self.btn_elevate.setStyleSheet("""
            QPushButton {
                background-color: #78350f;
                color: #fef08a;
                border: 1px solid #b45309;
                border-radius: 6px;
                font-size: 12px;
                font-weight: 700;
                padding: 6px 14px;
            }
            QPushButton:hover {
                background-color: #b45309;
                color: #ffffff;
            }
        """)

        def on_elevate_clicked():
            from core.utilities import relaunch_as_admin

            if relaunch_as_admin():
                self._force_exit()
            else:
                QMessageBox.warning(
                    self,
                    "Administrator restart",
                    "Could not restart as administrator. "
                    "The UAC prompt may have been canceled.",
                )

        self.btn_elevate.clicked.connect(on_elevate_clicked)
        banner_layout.addWidget(self.btn_elevate, 0, Qt.AlignRight)
        self.sensor_warning_banner.setVisible(False)
        content_layout.addWidget(self.sensor_warning_banner)

        # 1. Metric Cards Grid
        metrics_grid = QGridLayout()
        metrics_grid.setSpacing(16)
        self.cards = {
            "CPU": MetricCard(
                "CPU", "🧠", with_progress=True, with_secondary_progress=True
            ),
            "RAM": MetricCard("RAM", "🗄️", with_progress=True),
            "Disk": MetricCard("Disk", "💾", with_progress=True),
            "GPU": MetricCard(
                "GPU", "🎮", with_progress=True, with_secondary_progress=True
            ),
            "Network": MetricCard("Network", "🌐", with_progress=False),
        }
        metrics_grid.addWidget(self.cards["CPU"], 0, 0)
        metrics_grid.addWidget(self.cards["RAM"], 0, 1)
        metrics_grid.addWidget(self.cards["Disk"], 0, 2)
        metrics_grid.addWidget(self.cards["GPU"], 0, 3)
        metrics_grid.addWidget(self.cards["Network"], 0, 4)
        content_layout.addLayout(metrics_grid)

        # Quick Utilities Action Toolbar
        utilities_bar = QFrame()
        utilities_bar.setStyleSheet("""
            QFrame {
                background-color: #101828;
                border: 1px solid #243244;
                border-radius: 10px;
                padding: 6px 12px;
            }
        """)
        util_layout = QHBoxLayout(utilities_bar)
        util_layout.setContentsMargins(6, 4, 6, 4)
        util_layout.setSpacing(10)

        lbl_util = QLabel("⚡ Quick Tools:")
        lbl_util.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 600;")
        util_layout.addWidget(lbl_util)

        btn_ram_clean = QPushButton("🧹 Trim RAM")
        btn_ram_clean.setToolTip(
            "Reclaim cached process working-set memory across Windows."
        )
        btn_ram_clean.setCursor(Qt.PointingHandCursor)
        btn_ram_clean.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #38bdf8;
                border: 1px solid #0284c7;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #0284c7; color: #ffffff; }
        """)

        def on_clean_ram_clicked():
            from core.utilities import clean_ram

            self._run_action(
                btn_ram_clean,
                clean_ram,
                lambda result: self.status.setText(f"Utility: {result[1]}"),
            )

        btn_ram_clean.clicked.connect(on_clean_ram_clicked)
        util_layout.addWidget(btn_ram_clean)

        btn_disk_clean = QPushButton("🗑️ Clean Temp Files")
        btn_disk_clean.setToolTip(
            (
                "Delete only regular files older than 24 hours "
                "from the temp directory; skip folders and links."
            )
        )
        btn_disk_clean.setCursor(Qt.PointingHandCursor)
        btn_disk_clean.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #f472b6;
                border: 1px solid #db2777;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #db2777; color: #ffffff; }
        """)

        def on_clean_disk_clicked():
            from core.utilities import clean_disk_temp

            self._run_action(
                btn_disk_clean,
                clean_disk_temp,
                lambda result: self.status.setText(f"Utility: {result[1]}"),
            )

        btn_disk_clean.clicked.connect(on_clean_disk_clicked)
        util_layout.addWidget(btn_disk_clean)

        self.btn_game_mode = QPushButton("🎮 Toggle Game Mode")
        self.btn_game_mode.setToolTip(
            "Engage or disengage Do-Not-Disturb and high-res telemetry."
        )
        self.btn_game_mode.setCursor(Qt.PointingHandCursor)
        self.btn_game_mode.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #a78bfa;
                border: 1px solid #7c3aed;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #7c3aed; color: #ffffff; }
        """)
        self.btn_game_mode.clicked.connect(self._toggle_game_mode)
        util_layout.addWidget(self.btn_game_mode)

        btn_diag_quick = QPushButton("🧠 Run AI Diagnostics")
        btn_diag_quick.setToolTip("Request immediate local LLM triage.")
        btn_diag_quick.setCursor(Qt.PointingHandCursor)
        btn_diag_quick.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #34d399;
                border: 1px solid #059669;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #059669; color: #ffffff; }
        """)
        btn_diag_quick.clicked.connect(self._run_diagnostics)
        util_layout.addWidget(btn_diag_quick)

        btn_drivers = QPushButton("🧰 Drivers & Firmware")
        btn_drivers.setToolTip("Inspect installed drivers and check for updates.")
        btn_drivers.setCursor(Qt.PointingHandCursor)
        btn_drivers.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #38bdf8;
                border: 1px solid #0284c7;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #0284c7; color: #ffffff; }
        """)

        def on_drivers_clicked():
            self._show_drivers_dialog()

        btn_drivers.clicked.connect(on_drivers_clicked)
        util_layout.addWidget(btn_drivers)

        util_layout.addStretch()
        content_layout.addWidget(utilities_bar)

        # 2. Performance History Chart
        self.chart = TelemetryChartWidget(
            title="Performance History (Latest 60 samples)", max_points=60
        )
        recent_history = self.db_manager.get_recent_metrics(minutes=15)
        self.chart.load_history(recent_history)
        content_layout.addWidget(self.chart)

        # 2.5 Predictive Maintenance & Hardware Wear Tracking Card
        predictive_card = QFrame()
        predictive_card.setObjectName("predictiveCard")
        predictive_card.setStyleSheet("""
            #predictiveCard {
                background-color: #101828;
                border: 1px solid #243244;
                border-radius: 12px;
                padding: 12px 16px;
            }
        """)
        pred_layout = QVBoxLayout(predictive_card)
        pred_layout.setContentsMargins(8, 8, 8, 8)
        pred_layout.setSpacing(8)

        pred_header = QHBoxLayout()
        pred_title = QLabel(
            ("🛡️ Predictive Hardware Wear & Thermal Degradation Tracking")
        )
        pred_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #eaf1ff;")
        pred_hw_badge = QLabel(
            "Generic reference values • hardware profile configurable in config.py"
        )
        pred_hw_badge.setStyleSheet(
            (
                "font-size: 11px; color: #38bdf8; background-color: #0c4a6e; "
                "border-radius: 4px; padding: 4px 8px; font-weight: 600;"
            )
        )
        pred_header.addWidget(pred_title)
        pred_header.addStretch()
        pred_header.addWidget(pred_hw_badge)
        pred_layout.addLayout(pred_header)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)

        self.lbl_pred_cooling = QLabel("🌊 AIO Liquid Efficiency: Initializing...")
        self.lbl_pred_cooling.setStyleSheet(
            (
                "background-color: #071120; border: 1px solid #1e293b; border-radius: "
                "8px; padding: 10px; color: #a5f3fc; font-size: 12px; font-weight: 600;"
            )
        )
        stats_row.addWidget(self.lbl_pred_cooling, 1)

        self.lbl_pred_hotspot = QLabel("🔥 GPU Hotspot Spread: Initializing...")
        self.lbl_pred_hotspot.setStyleSheet(
            (
                "background-color: #071120; border: 1px solid #1e293b; border-radius: "
                "8px; padding: 10px; color: #fed7aa; font-size: 12px; font-weight: 600;"
            )
        )
        stats_row.addWidget(self.lbl_pred_hotspot, 1)

        self.lbl_pred_ssd = QLabel("💾 NVMe Flash Health: Initializing...")
        self.lbl_pred_ssd.setStyleSheet(
            (
                "background-color: #071120; border: 1px solid #1e293b; border-radius: "
                "8px; padding: 10px; color: #86efac; font-size: 12px; font-weight: 600;"
            )
        )
        stats_row.addWidget(self.lbl_pred_ssd, 1)
        pred_layout.addLayout(stats_row)

        self.lbl_pred_advisory = QLabel(
            "Analyzing physical thermal resistance and wear baselines..."
        )
        self.lbl_pred_advisory.setStyleSheet(
            "font-size: 12px; color: #94a3b8; font-style: italic; padding-top: 2px;"
        )
        self.lbl_pred_advisory.setWordWrap(True)
        pred_layout.addWidget(self.lbl_pred_advisory)

        content_layout.addWidget(predictive_card)

        # 3. Lower Grid: Alerts, Timeline, Logs
        lower_grid = QGridLayout()
        lower_grid.setSpacing(16)

        self.alerts_list = QListWidget()
        self.alerts_list.setStyleSheet(
            "QListWidget { background-color: #0b1220; "
            "border-radius: 8px; padding: 8px; }"
        )
        self.alerts_list.setWordWrap(True)
        self.alerts_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        alerts_frame = MetricCard("Alerts", "🚨", with_progress=False)
        alerts_frame.value_label.hide()
        alerts_frame.layout.addWidget(self.alerts_list)
        lower_grid.addWidget(alerts_frame, 0, 0, 1, 2)

        self.timeline_list = QListWidget()
        self.timeline_list.setStyleSheet(
            "QListWidget { background-color: #0b1220; "
            "border-radius: 8px; padding: 8px; }"
        )
        self.timeline_list.setWordWrap(True)
        self.timeline_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        timeline_frame = MetricCard("Threat Timeline", "🕒", with_progress=False)
        timeline_frame.value_label.hide()
        timeline_frame.layout.addWidget(self.timeline_list)
        lower_grid.addWidget(timeline_frame, 0, 2)

        self.log_list = QListWidget()
        self.log_list.setStyleSheet(
            "QListWidget { background-color: #06121a; "
            "border-radius: 8px; padding: 8px; }"
        )
        self.log_list.setWordWrap(True)
        self.log_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        log_frame = MetricCard("Log Panel", "📜", with_progress=False)
        log_frame.value_label.hide()
        log_frame.layout.addWidget(self.log_list)
        lower_grid.addWidget(log_frame, 1, 0, 1, 3)

        content_layout.addLayout(lower_grid)

        self.status = QLabel("Status: Monitoring active • Background thread running")
        self.status.setStyleSheet("font-size: 14px; color: #5eead4; padding-top: 4px;")
        content_layout.addWidget(self.status)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(view)
        return scroll

    def _create_threats_view(self) -> QWidget:
        """View 1: Threat Detection & AI Diagnostics."""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        header_layout = QHBoxLayout()
        header = QLabel("Threat Detection & AI Diagnostics")
        header.setStyleSheet("font-size: 28px; font-weight: bold; color: #f8fafc;")
        header_layout.addWidget(header, 1)

        # Manual trigger for the configured local LLM backend.
        self.btn_run_diagnostics = QPushButton("⚡  Run AI Diagnostics", self)
        self.btn_run_diagnostics.setCursor(Qt.PointingHandCursor)
        self.btn_run_diagnostics.setStyleSheet("""
            QPushButton {
                background-color: #0284c7;
                color: #ffffff;
                font-size: 13px;
                font-weight: 600;
                padding: 8px 16px;
                border-radius: 8px;
                border: none;
            }
            QPushButton:hover {
                background-color: #0369a1;
            }
            QPushButton:pressed {
                background-color: #075985;
            }
        """)
        self.btn_run_diagnostics.clicked.connect(
            lambda: self.trigger_ai_diagnostics(auto_triggered=False)
        )
        header_layout.addWidget(self.btn_run_diagnostics, 0, Qt.AlignRight)
        layout.addLayout(header_layout)

        subheader = QLabel(
            "Automated anomaly evaluation, incident scoring, and diagnostic summaries"
        )
        subheader.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        layout.addWidget(subheader)

        # AI Diagnostics Container Card
        card = QFrame()
        card.setStyleSheet(
            (
                "background-color: #101828; border: 1px solid "
                "#243244; border-radius: 12px; padding: 16px;"
            )
        )
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(10)

        diag_title_layout = QHBoxLayout()
        diag_title = QLabel("🤖 Local LLM Diagnostic Engine")
        diag_title.setStyleSheet("font-size: 17px; font-weight: 600; color: #38bdf8;")
        diag_title_layout.addWidget(diag_title, 1)

        self.ai_engine_badge = QLabel(
            f"Engine: {self.chat_engine.backend.upper()} ({self.chat_engine.model})"
        )
        self.ai_engine_badge.setStyleSheet(
            (
                "font-size: 12px; color: #94a3b8; background-color: "
                "#1e293b; padding: 3px 8px; border-radius: 4px;"
            )
        )
        diag_title_layout.addWidget(self.ai_engine_badge, 0, Qt.AlignRight)
        card_layout.addLayout(diag_title_layout)

        self.ai_output = QTextEdit()
        self.ai_output.setReadOnly(True)
        self.ai_output.setStyleSheet("""
            QTextEdit {
                background-color: #08111e;
                border: 1px solid #1f2937;
                border-radius: 8px;
                color: #e2e8f0;
                font-size: 13px;
                line-height: 1.5;
                padding: 12px;
            }
        """)
        self.ai_output.setPlainText(
            "AI Diagnostics standing by. "
            + (
                "Critical sensor spikes automatically trigger local model triage. "
                if AUTO_DIAGNOSTICS_ENABLED
                else (
                    "Automatic triage is OFF by default (see config.py); "
                    "critical spikes are logged for manual review. "
                )
            )
            + "Manual diagnostics can also be dispatched at any time."
        )
        card_layout.addWidget(self.ai_output)

        self.ai_status_label = QLabel("Diagnostics Status: Ready")
        self.ai_status_label.setStyleSheet("font-size: 12px; color: #34d399;")
        card_layout.addWidget(self.ai_status_label)

        layout.addWidget(card)

        # Threat Feed
        timeline_label = QLabel("Active Threat & Incident Feed")
        timeline_label.setStyleSheet(
            "font-size: 16px; font-weight: 600; color: #f8fafc; margin-top: 8px;"
        )
        layout.addWidget(timeline_label)

        self.threats_full_list = QListWidget()
        self.threats_full_list.setStyleSheet(
            (
                "QListWidget { background-color: #0b1220; border: 1px "
                "solid #1f2937; border-radius: 8px; padding: 8px; }"
            )
        )
        layout.addWidget(self.threats_full_list)

        return view

    def _check_and_trigger_auto_diagnostics(
        self, trigger_metric: str, trigger_message: str
    ):
        (
            "Enforces rate-limiting and dispatches automated AI diagnostics on "
            "critical anomalies."
        )
        if not AUTO_DIAGNOSTICS_ENABLED:
            return
        # Suppress during gaming or on high GPU load to prevent frame drops
        if hasattr(self, "game_mode_mgr") and self.game_mode_mgr.is_active:
            return
        if "gpu_usage" in trigger_metric.lower():
            return
        now = time.time()
        # Ensure worker is not actively processing
        if self.diag_worker and self.diag_worker.isRunning():
            return
        # Ensure cooldown period has elapsed
        if now - self.last_auto_diag_time < AUTO_DIAG_COOLDOWN_SECONDS:
            return

        self.last_auto_diag_time = now

        dispatch_notice = (
            f"[CRITICAL EVENT] {trigger_metric.upper()} threshold "
            f"breached — dispatching automated local AI diagnosis..."
        )
        _capped_insert(self.log_list, make_list_item(dispatch_notice, "critical"))
        if hasattr(self, "logs_full_list"):
            _capped_insert(
                self.logs_full_list, make_list_item(dispatch_notice, "critical")
            )

        # Dispatch automated analysis
        self.trigger_ai_diagnostics(auto_triggered=True, trigger_reason=trigger_message)

    def _show_drivers_dialog(self):
        "Displays the Hardware Drivers & Firmware Management dialog."
        from PySide6.QtWidgets import (
            QDialog,
            QTableWidget,
            QTableWidgetItem,
            QHeaderView,
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("🧰 Hardware Drivers & Firmware Audit")
        dlg.setMinimumSize(720, 480)
        dlg.setStyleSheet(
            (
                "\n"
                "            QDialog { background-color: #08111e; border: 1px solid "
                "#243244; border-radius: 12px; }\n"
                "            QLabel { color: #f8fafc; }\n"
                "            QTableWidget { background-color: #0b1220; color: #f8fafc; "
                "gridline-color: #1e293b; border-radius: 8px; }\n"
                "            QHeaderView::section { background-color: "
                "#101828; color: "
                "#38bdf8; font-weight: 600; "
                "border: 1px solid #1e293b; padding: 6px; }\n"
                "        "
            )
        )
        d_layout = QVBoxLayout(dlg)
        d_layout.setContentsMargins(20, 16, 20, 16)
        d_layout.setSpacing(12)

        # Header
        h_row = QHBoxLayout()
        t_lbl = QLabel("🧰 System Drivers & Firmware Status")
        t_lbl.setStyleSheet("font-size: 18px; font-weight: bold; color: #f8fafc;")
        h_row.addWidget(t_lbl, 1)

        btn_pnp = QPushButton("🔄 Scan Hardware (PnP)")
        btn_pnp.setCursor(Qt.PointingHandCursor)
        btn_pnp.setStyleSheet(
            (
                "\n"
                "            QPushButton { background-color: #0284c7; color: white; "
                "border-radius: 6px; padding: 6px 14px; font-weight: 600; font-size: "
                "12px; }\n"
                "            QPushButton:hover { background-color: #0369a1; }\n"
                "        "
            )
        )

        def on_pnp_result(result):
            if not (dialog_open and isValid(dlg) and isValid(info_lbl)):
                return
            msg = (
                result[1]
                if isinstance(result, (tuple, list)) and len(result) > 1
                else str(result)
            )
            info_lbl.setText(msg)

        def on_pnp_scan():
            self._run_action(
                btn_pnp, self.driver_manager.scan_for_hardware_changes, on_pnp_result
            )

        btn_pnp.clicked.connect(on_pnp_scan)
        h_row.addWidget(btn_pnp)

        btn_devmgmt = QPushButton("🛠️ Device Manager")
        btn_devmgmt.setCursor(Qt.PointingHandCursor)
        btn_devmgmt.setStyleSheet(
            (
                "\n"
                "            QPushButton { background-color: #1e293b; color: #cbd5e1; "
                "border: 1px solid #334155; border-radius: 6px; padding: 6px 14px; "
                "font-size: 12px; }\n"
                "            QPushButton:hover { background-color: "
                "#334155; color: white; "
                "}\n"
                "        "
            )
        )

        def open_device_manager():
            ok = self.driver_manager.launch_device_manager()
            if isValid(info_lbl):
                info_lbl.setText(
                    "Device Manager opened."
                    if ok
                    else "Device Manager is unavailable on this host or failed to open."
                )

        btn_devmgmt.clicked.connect(open_device_manager)
        h_row.addWidget(btn_devmgmt)
        d_layout.addLayout(h_row)

        # Drivers Table
        table = QTableWidget()
        drivers = []
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels(
            ["Device Name", "Category", "Version", "Driver Date", "Status"]
        )
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        table.setRowCount(len(drivers))

        dialog_open = True

        def show_drivers(result):
            if not (
                dialog_open and isValid(dlg) and isValid(table) and isValid(info_lbl)
            ):
                return
            drivers = result if isinstance(result, list) else []
            table.setRowCount(len(drivers))
            for row, drv in enumerate(drivers):
                for col, key in enumerate(
                    ("device_name", "category", "version", "driver_date", "status")
                ):
                    table.setItem(row, col, QTableWidgetItem(drv.get(key, "")))
            info_lbl.setText(
                f"Discovered drivers: {len(drivers)}"
                if drivers
                else (
                    "Driver inventory unavailable. Requires "
                    "Windows and working CIM providers."
                )
            )

        d_layout.addWidget(table, 1)

        # Footer Actions
        f_row = QHBoxLayout()
        info_lbl = QLabel(f"Total discovered drivers: {len(drivers)}")
        info_lbl.setStyleSheet("font-size: 11px; color: #64748b;")
        f_row.addWidget(info_lbl, 1)

        btn_close = QPushButton("Close")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet(
            "background-color: #1e293b; color: #94a3b8; "
            "border-radius: 6px; padding: 6px 16px;"
        )
        btn_close.clicked.connect(dlg.close)
        f_row.addWidget(btn_close)
        d_layout.addLayout(f_row)

        self._run_action(btn_pnp, self.driver_manager.scan_drivers, show_drivers)
        try:
            dlg.exec()
        finally:
            dialog_open = False
            if isValid(dlg):
                dlg.deleteLater()

    def _run_diagnostics(self):
        """Dispatches an on-demand AI diagnostic triage."""
        self.trigger_ai_diagnostics(auto_triggered=False)

    def trigger_ai_diagnostics(
        self, auto_triggered: bool = False, trigger_reason: str | None = None
    ):
        """Dispatches an asynchronous background AI diagnosis run."""
        if self.diag_worker and self.diag_worker.isRunning():
            return

        if auto_triggered:
            self.ai_status_label.setText(
                f"Diagnostics Status: [AUTO-TRIAGE] Evaluating "
                f"critical event: {trigger_reason}..."
            )
            self.ai_status_label.setStyleSheet(
                "font-size: 12px; color: #fb7185; font-weight: 600;"
            )
        else:
            self.ai_status_label.setText(
                "Diagnostics Status: Querying configured local model..."
            )
            self.ai_status_label.setStyleSheet("font-size: 12px; color: #38bdf8;")

        self.btn_run_diagnostics.setEnabled(False)

        alerts = self.db_manager.get_recent_alerts(limit=5)
        self.diag_worker = DiagnosticsWorker(
            metrics=self.latest_metrics,
            alerts=alerts,
            health_score=self.latest_health,
            trigger_reason=trigger_reason,
            auto_triggered=auto_triggered,
        )
        self.diag_worker.diagnostics_ready.connect(self._on_diagnostics_completed)
        self.diag_worker.start()

    def _on_diagnostics_completed(self, result: dict):
        (
            "Handles completion of the AI diagnostics background thread and injects "
            "incident triage into logs."
        )
        self.btn_run_diagnostics.setEnabled(True)
        source = result.get("source", "Sentinel AI")
        assessment = result.get("assessment", "")
        summary = result.get("summary", "")
        recs = result.get("recommendations", [])
        auto_triggered = result.get("auto_triggered", False)
        ts = result.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        mode_badge = "[AUTO-TRIAGE]" if auto_triggered else "[MANUAL DIAG]"
        self.ai_engine_badge.setText(f"Engine: {source} {mode_badge}")
        formatted_text = (
            assessment
            + "\n\n### ACTIONABLE RECOMMENDATIONS:\n"
            + "\n".join(f"- {r}" for r in recs)
        )
        self.ai_output.setPlainText(formatted_text)

        status_msg = (
            f"Automated incident triage completed at {ts}"
            if auto_triggered
            else f"Analysis completed at {ts}"
        )
        self.ai_status_label.setText(f"Diagnostics Status: {status_msg}")
        self.ai_status_label.setStyleSheet(
            "font-size: 12px; color: #34d399; font-weight: 500;"
        )

        # Audit log injection
        _capped_insert(self.log_list, make_list_item(f"{mode_badge} {ts} - {summary}"))
        if hasattr(self, "logs_full_list"):
            _capped_insert(
                self.logs_full_list, make_list_item(f"{mode_badge} {ts} - {summary}")
            )

        # If triggered automatically by a critical anomaly, pin incident triage to
        # alerts and timeline
        if auto_triggered:
            triage_item = f"🤖 AI Incident Triage: {summary}"
            _capped_insert(
                self.alerts_list, make_list_item(f"{ts} • {triage_item}", "critical")
            )
            _capped_insert(
                self.timeline_list, make_list_item(f"{ts} • {triage_item}", "critical")
            )
            if hasattr(self, "alerts_full_list"):
                _capped_insert(
                    self.alerts_full_list,
                    make_list_item(f"{ts} • {triage_item}", "critical"),
                )
            if hasattr(self, "threats_full_list"):
                _capped_insert(
                    self.threats_full_list,
                    make_list_item(f"{ts} • {triage_item}", "critical"),
                )

            # Persist automated incident triage alert to SQLite database
            try:
                self.db_manager.insert_alert(
                    "ai_incident_triage", "critical", triage_item
                )
            except Exception:
                pass

    def _create_logs_view(self) -> QWidget:
        """View 2: System & Telemetry Logs."""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        header = QLabel("System & Telemetry Logs")
        header.setStyleSheet("font-size: 28px; font-weight: bold; color: #f8fafc;")
        layout.addWidget(header)

        subheader = QLabel(
            "Complete event journal and persistent SQLite telemetry logs"
        )
        subheader.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        layout.addWidget(subheader)

        self.logs_full_list = QListWidget()
        self.logs_full_list.setStyleSheet(
            (
                "QListWidget { background-color: #06121a; border: 1px solid "
                "#1f2937; border-radius: 8px; padding: 8px; font-family: monospace; }"
            )
        )
        layout.addWidget(self.logs_full_list)

        return view

    def _create_alerts_view(self) -> QWidget:
        """View 3: Historical & Active Alerts."""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        header = QLabel("System Alerts & Threshold Violations")
        header.setStyleSheet("font-size: 28px; font-weight: bold; color: #f8fafc;")
        layout.addWidget(header)

        subheader = QLabel(
            "All recorded warnings, critical excursions, and normalization events"
        )
        subheader.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        layout.addWidget(subheader)

        self.alerts_full_list = QListWidget()
        self.alerts_full_list.setStyleSheet(
            (
                "QListWidget { background-color: #0b1220; border: 1px "
                "solid #1f2937; border-radius: 8px; padding: 8px; }"
            )
        )
        layout.addWidget(self.alerts_full_list)

        try:
            stored_alerts = self.db_manager.get_recent_alerts(limit=50)
            for a in stored_alerts:
                ts = a.get("timestamp", "")
                sev = a.get("severity", "info")
                msg = a.get("message", "")
                self.alerts_full_list.addItem(make_list_item(f"{ts} • {msg}", sev))
        except Exception:
            pass

        return view

    # ------------------------------------------------------------------
    # History & Trends (blue-and-black theme)
    # ------------------------------------------------------------------
    _HISTORY_RANGES = [("Last 1 hour", 1), ("Last 24 hours", 24), ("Last 7 days", 168)]

    def _create_history_view(self) -> QWidget:
        """View 6: History & Trends - long-range telemetry, blue on black."""
        view = QWidget()
        view.setStyleSheet("background-color: #000000;")
        layout = QVBoxLayout(view)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        header = QLabel("📈 History & Trends")
        header.setStyleSheet(
            "font-size: 28px; font-weight: bold; "
            "color: #dbeafe; background: transparent;"
        )
        layout.addWidget(header)
        subheader = QLabel(
            "Long-range telemetry from the local "
            "database (blue markers = gaming sessions)"
        )
        subheader.setStyleSheet(
            "font-size: 13px; color: #60a5fa; background: transparent;"
        )
        layout.addWidget(subheader)

        combo_style = (
            "QComboBox { background-color: #020617; "
            "color: #dbeafe; border: 1px solid #2563eb; "
            "border-radius: 6px; padding: 6px 10px; font-size: 13px; } "
            "QComboBox:hover { border-color: #38bdf8; }"
        )
        btn_style = (
            "QPushButton { background-color: #2563eb; color: #ffffff; "
            "font-size: 13px; font-weight: 600; "
            "padding: 7px 16px; border-radius: 8px; border: none; } "
            "QPushButton:hover { background-color: #1d4ed8; }"
        )
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Range:"))
        self.history_range_combo = QComboBox()
        self.history_range_combo.setStyleSheet(combo_style)
        for label, hours in self._HISTORY_RANGES:
            self.history_range_combo.addItem(label, hours)
        self.history_range_combo.setCurrentIndex(1)
        controls.addWidget(self.history_range_combo)
        controls.addWidget(QLabel("Metric:"))
        self.history_metric_combo = QComboBox()
        self.history_metric_combo.setStyleSheet(combo_style)
        for key, label in HISTORY_METRIC_COLUMNS.items():
            self.history_metric_combo.addItem(label, key)
        controls.addWidget(self.history_metric_combo)
        btn_refresh = QPushButton("↻ Refresh")
        btn_refresh.setStyleSheet(btn_style)
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.clicked.connect(self._refresh_history)
        controls.addWidget(btn_refresh)
        btn_export = QPushButton("⬇ Export CSV")
        btn_export.setStyleSheet(btn_style)
        btn_export.setCursor(Qt.PointingHandCursor)
        btn_export.clicked.connect(self._export_history_csv)
        controls.addWidget(btn_export)
        controls.addStretch()
        for lbl in controls.findChildren(QLabel):
            lbl.setStyleSheet(
                "color: #93c5fd; font-size: 13px; background: transparent;"
            )
        layout.addLayout(controls)
        self.history_range_combo.currentIndexChanged.connect(self._refresh_history)
        self.history_metric_combo.currentIndexChanged.connect(self._refresh_history)

        stats_row = QHBoxLayout()
        self.history_stat_labels = {}
        for name in ("Minimum", "Average", "Peak", "Samples"):
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #020617; border: 1px solid #1e3a8a; "
                "border-radius: 10px; padding: 8px; } "
                "QLabel { background: transparent; border: none; padding: 0px; }"
            )
            card_layout = QVBoxLayout(card)
            title = QLabel(name)
            title.setStyleSheet("font-size: 11px; font-weight: 700; color: #60a5fa;")
            value = QLabel("—")
            value.setStyleSheet("font-size: 20px; font-weight: bold; color: #38bdf8;")
            card_layout.addWidget(title)
            card_layout.addWidget(value)
            stats_row.addWidget(card)
            self.history_stat_labels[name] = value
        layout.addLayout(stats_row)

        self.history_chart = HistoryChartWidget(title="History")
        layout.addWidget(self.history_chart)

        sessions_title = QLabel("Gaming sessions in range")
        sessions_title.setStyleSheet(
            "font-size: 14px; font-weight: 600; "
            "color: #bfdbfe; background: transparent;"
        )
        layout.addWidget(sessions_title)
        self.history_sessions_list = QListWidget()
        self.history_sessions_list.setStyleSheet(
            (
                "QListWidget { background-color: #000000; border: 1px solid "
                "#1e3a8a; border-radius: 8px; padding: 6px; color: #bfdbfe; }"
            )
        )
        self.history_sessions_list.setMaximumHeight(110)
        layout.addWidget(self.history_sessions_list)

        self.history_status = QLabel("")
        self.history_status.setStyleSheet(
            "font-size: 12px; color: #60a5fa; background: transparent;"
        )
        layout.addWidget(self.history_status)
        return view

    def _history_window(self):
        from datetime import timezone as _tz

        hours = float(self.history_range_combo.currentData() or 24)
        end = datetime.now(_tz.utc)
        return hours, end - timedelta(hours=hours), end

    def _refresh_history(self):
        """Reload chart, stats, and session markers for the current pickers."""
        try:
            hours, start, end = self._history_window()
            metric = self.history_metric_combo.currentData()
            label = HISTORY_METRIC_COLUMNS.get(metric, metric)
            unit = "°C" if metric.endswith("_temp") else "%"
            series = self.db_manager.get_history_series(hours=hours, metric=metric)
            stats = self.db_manager.get_history_stats(hours=hours, metric=metric)
            sessions = self.db_manager.get_gaming_sessions_in_range(start, end)
            self.history_chart.title_label.setText(label)
            self.history_chart.set_series(
                series,
                sessions=sessions,
                range_start=start.replace(tzinfo=None),
                range_end=end.replace(tzinfo=None),
                unit=unit,
            )

            def fmt(v):
                return "—" if v is None else f"{v:.1f}{unit}"

            self.history_stat_labels["Minimum"].setText(fmt(stats["min"]))
            self.history_stat_labels["Average"].setText(fmt(stats["avg"]))
            self.history_stat_labels["Peak"].setText(fmt(stats["max"]))
            self.history_stat_labels["Samples"].setText(str(stats["count"]))
            self.history_sessions_list.clear()
            if sessions:
                for s in sessions:
                    dur = s.get("duration_seconds")
                    dur_txt = f" • {int(dur) // 60}m" if dur else ""
                    self.history_sessions_list.addItem(
                        (
                            f"🎮 {s.get('game_title', 'Game')} • "
                            f"{s.get('start_time', '')} → "
                            f"{s.get('end_time') or 'running'}{dur_txt}"
                        )
                    )
            else:
                self.history_sessions_list.addItem("No gaming sessions in this range.")
            self.history_status.setText(
                f"Loaded {stats['count']} samples • {label} • last {int(hours)}h"
            )
        except Exception as exc:
            self.history_status.setText(f"History unavailable: {exc}")

    def _export_history_csv(self):
        """Export full snapshots for the selected range to a CSV file."""
        try:
            hours, start, end = self._history_window()
            rows = self.db_manager.get_snapshots_in_range(start, end)
            if not rows:
                self.history_status.setText(
                    "Nothing to export - no samples in this range yet."
                )
                return
            default_name = (
                f"sentinel_history_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
            )
            path, _filter = QFileDialog.getSaveFileName(
                self, "Export History CSV", default_name, "CSV Files (*.csv)"
            )
            if not path:
                return
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
            self.history_status.setText(f"Exported {len(rows)} rows to {path}")
        except Exception as exc:
            self.history_status.setText(f"Export failed: {exc}")

    def _create_chat_view(self) -> QWidget:
        (
            "View 4: Interactive 'Ask Sentinel' AI Chat with live telemetry and wear "
            "context injection."
        )
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        # 1. Header Row
        header_row = QHBoxLayout()
        title_box = QVBoxLayout()
        chat_title = QLabel("💬 Ask Sentinel AI")
        chat_title.setStyleSheet("font-size: 26px; font-weight: bold; color: #f8fafc;")
        chat_desc = QLabel(
            "Interactive Hardware Diagnostics & "
            "System Performance Engineering Assistant"
        )
        chat_desc.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        title_box.addWidget(chat_title)
        title_box.addWidget(chat_desc)
        header_row.addLayout(title_box, 1)

        self.chat_backend_badge = QLabel(
            f"🟡 Checking {self.chat_engine.backend} ({self.chat_engine.model})…"
        )
        self.chat_backend_badge.setStyleSheet(
            "font-size: 11px; font-weight: 600; color: "
            "#34d399; background-color: #064e3b; "
            "border: 1px solid #059669; border-radius: 6px; padding: 6px 12px;"
        )
        header_row.addWidget(self.chat_backend_badge, 0, Qt.AlignVCenter)
        layout.addLayout(header_row)

        # 2. Suggested Prompts Action Pills
        pills_frame = QFrame()
        pills_frame.setStyleSheet(
            (
                "background-color: #0b1220; border: 1px solid "
                "#1e293b; border-radius: 8px; padding: 4px;"
            )
        )
        pills_layout = QHBoxLayout(pills_frame)
        pills_layout.setContentsMargins(8, 4, 8, 4)
        pills_layout.setSpacing(8)

        pills_label = QLabel("Quick Prompts:")
        pills_label.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        pills_layout.addWidget(pills_label)

        suggested_prompts = [
            "🔍 System Stability Triage",
            "🌡️ Cooling Performance",
            "🔥 GPU Temperature & VRAM Check",
            "🎮 Review Gaming Thermals",
            "💾 NVMe Health & Lifespan",
        ]

        pill_style = """
            QPushButton {
                background-color: #1e293b;
                color: #38bdf8;
                border: 1px solid #0284c7;
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 11px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: #0284c7;
                color: #ffffff;
            }
        """
        for prompt_text in suggested_prompts:
            btn_pill = QPushButton(prompt_text)
            btn_pill.setCursor(Qt.PointingHandCursor)
            btn_pill.setStyleSheet(pill_style)
            clean_text = prompt_text.split(" ", 1)[1]
            btn_pill.clicked.connect(
                lambda checked, pt=clean_text: self._send_chat_query(pt)
            )
            pills_layout.addWidget(btn_pill)

        pills_layout.addStretch()
        layout.addWidget(pills_frame)

        # 3. Chat History Scroll Area
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setStyleSheet("""
            QScrollArea {
                background-color: #0b1220;
                border: 1px solid #1e293b;
                border-radius: 12px;
            }
            QScrollBar:vertical {
                background: #0b1220;
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: #243244;
                border-radius: 4px;
                min-height: 20px;
            }
        """)

        self.chat_container = QWidget()
        self.chat_container.setStyleSheet("background-color: transparent;")
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(16, 16, 16, 16)
        self.chat_layout.setSpacing(12)
        self.chat_layout.addStretch()

        self.chat_scroll.setWidget(self.chat_container)
        layout.addWidget(self.chat_scroll, 1)

        # Initial welcome greeting bubble
        welcome_msg = (
            "👋 Greetings! I am Sentinel AI, your dedicated "
            "hardware diagnostics and performance assistant.\n\n"
            "I use available live telemetry and detected or configured "
            "hardware details. Unknown components are not assumed.\n\n"
            "Ask about current thermals, system performance, "
            "storage SMART data, or past gaming sessions."
        )
        self._append_chat_bubble(
            "assistant",
            welcome_msg,
            source="Sentinel Core",
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

        # 4. Message Input & Action Bar
        input_card = QFrame()
        input_card.setStyleSheet("""
            QFrame {
                background-color: #101828;
                border: 1px solid #243244;
                border-radius: 10px;
                padding: 6px;
            }
        """)
        input_layout = QHBoxLayout(input_card)
        input_layout.setContentsMargins(6, 4, 6, 4)
        input_layout.setSpacing(8)

        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText(
            (
                "Ask Sentinel about your hardware, cooling "
                "efficiency, gaming thermals, or optimizations..."
            )
        )
        self.chat_input.setStyleSheet("""
            QLineEdit {
                background-color: #0b1220;
                color: #f8fafc;
                border: 1px solid #1e293b;
                border-radius: 6px;
                padding: 10px 14px;
                font-size: 13px;
            }
            QLineEdit:focus {
                border: 1px solid #38bdf8;
            }
        """)
        self.chat_input.returnPressed.connect(
            lambda: self._send_chat_query(self.chat_input.text().strip())
        )
        input_layout.addWidget(self.chat_input, 1)

        self.btn_chat_send = QPushButton("Send 🚀")
        self.btn_chat_send.setCursor(Qt.PointingHandCursor)
        self.btn_chat_send.setStyleSheet("""
            QPushButton {
                background-color: #0284c7;
                color: #ffffff;
                font-size: 13px;
                font-weight: 600;
                border-radius: 6px;
                padding: 10px 18px;
                border: none;
            }
            QPushButton:hover {
                background-color: #0369a1;
            }
            QPushButton:disabled {
                background-color: #1e293b;
                color: #64748b;
            }
        """)
        self.btn_chat_send.clicked.connect(
            lambda checked=False: self._send_chat_query(self.chat_input.text().strip())
        )
        input_layout.addWidget(self.btn_chat_send)

        btn_clear = QPushButton("Clear")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setToolTip("Clear conversation history")
        btn_clear.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #94a3b8;
                font-size: 13px;
                font-weight: 500;
                border-radius: 6px;
                padding: 10px 14px;
                border: 1px solid #334155;
            }
            QPushButton:hover {
                background-color: #334155;
                color: #f8fafc;
            }
        """)
        btn_clear.clicked.connect(self._clear_chat_history)
        input_layout.addWidget(btn_clear)

        layout.addWidget(input_card)
        return view

    def _append_chat_bubble(
        self, role: str, text: str, source: str = "", timestamp: str = ""
    ):
        """Appends a styled conversation bubble to the chat scroll area."""
        bubble_row = QHBoxLayout()
        bubble_row.setContentsMargins(0, 0, 0, 0)

        card = QFrame()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 10)
        card_layout.setSpacing(4)

        if role == "user":
            bubble_row.addStretch()
            card.setStyleSheet("""
                QFrame {
                    background-color: #0f2942;
                    border: 1px solid #0284c7;
                    border-radius: 10px;
                    max-width: 650px;
                }
            """)
            lbl_meta = QLabel(f"👤 You • {timestamp}")
            lbl_meta.setStyleSheet("font-size: 11px; font-weight: 600; color: #7dd3fc;")
            lbl_body = QLabel(text)
            lbl_body.setStyleSheet("font-size: 13px; color: #f0f9ff;")
            lbl_body.setWordWrap(True)
            card_layout.addWidget(lbl_meta)
            card_layout.addWidget(lbl_body)
            bubble_row.addWidget(card)
        else:
            card.setStyleSheet("""
                QFrame {
                    background-color: #101828;
                    border: 1px solid #243244;
                    border-radius: 10px;
                    max-width: 750px;
                }
            """)
            src_str = f" • Source: {source}" if source else ""
            lbl_meta = QLabel(f"🛡️ Sentinel AI{src_str} • {timestamp}")
            lbl_meta.setStyleSheet("font-size: 11px; font-weight: 600; color: #38bdf8;")
            lbl_body = QLabel(text)
            lbl_body.setStyleSheet(
                "font-size: 13px; color: #e2e8f0; line-height: 140%;"
            )
            lbl_body.setWordWrap(True)
            card_layout.addWidget(lbl_meta)
            card_layout.addWidget(lbl_body)
            bubble_row.addWidget(card)
            bubble_row.addStretch()

        # Insert before stretch item at end of chat_layout
        insert_idx = max(0, self.chat_layout.count() - 1)
        self.chat_layout.insertLayout(insert_idx, bubble_row)

        # Auto-scroll to bottom
        def _scroll_to_bottom():
            if hasattr(self, "chat_scroll") and isValid(self.chat_scroll):
                bar = self.chat_scroll.verticalScrollBar()
                if isValid(bar):
                    bar.setValue(bar.maximum())

        QTimer.singleShot(60, _scroll_to_bottom)

    def _send_chat_query(self, user_msg: str):
        (
            "Sends user message to local inference "
            "backend with real-time hardware telemetry."
        )
        query = (user_msg or "").strip()
        if not query:
            return
        if self._chat_busy:
            # A previous inference is still running; ignore the overlapping send
            # so workers can't interleave history entries.
            return
        self._chat_busy = True

        self.chat_input.clear()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._append_chat_bubble("user", query, timestamp=now_str)

        # Disable input while processing
        self.btn_chat_send.setEnabled(False)
        self.btn_chat_send.setText("Thinking... ⏳")
        self.chat_input.setEnabled(False)

        try:
            # 1. Gather live hardware context
            predictive_data = None
            if hasattr(self, "predictive_engine"):
                try:
                    pa = self.predictive_engine.evaluate_system(
                        self.latest_metrics, self._last_storage_health
                    )
                    predictive_data = {
                        "cooling_efficiency": pa.cooling_efficiency_percent,
                        "thermal_resistance": pa.cpu_thermal_resistance,
                        "hotspot_delta": pa.gpu_hotspot_delta,
                        "ssd_years": pa.ssd_estimated_years_remaining,
                    }
                except Exception:
                    pass

            recent_sessions = None
            if hasattr(self, "db_manager"):
                try:
                    recent_sessions = self.db_manager.get_recent_gaming_sessions(
                        limit=3
                    )
                except Exception:
                    pass

            recent_alerts = None
            if hasattr(self, "db_manager"):
                try:
                    recent_alerts = self.db_manager.get_recent_alerts(limit=3)
                except Exception:
                    pass

            system_context = self.chat_engine.build_system_context(
                metrics=self.latest_metrics,
                predictive_data=predictive_data,
                storage_health=self._last_storage_health,
                recent_sessions=recent_sessions,
                alerts=recent_alerts,
            )

            # 2. Spawn ChatWorker in background QThread
            # A request owns its own conversation snapshot. Timed-out workers
            # can finish safely without mutating a later request's history.
            request_engine = copy.copy(self.chat_engine)
            request_engine.history = [turn.copy() for turn in self.chat_engine.history]
            self.chat_worker = ChatWorker(
                chat_engine=request_engine,
                user_message=query,
                system_context=system_context,
            )
            self.chat_worker.history_generation = self._chat_history_generation
            self._chat_workers.add(self.chat_worker)
            self.chat_worker.response_ready.connect(self._on_chat_response_ready)
            self.chat_worker.finished.connect(self._on_chat_finished)
            self.chat_worker.start()

            # Restore input after the configured timeout while retaining the worker.
            backend_count = 2 if request_engine.backend == "auto" else 1
            self._chat_watchdog_seconds = max(
                CHAT_WATCHDOG_SECONDS,
                request_engine.timeout_seconds * backend_count + 5,
            )
            self.chat_watchdog.start(int(self._chat_watchdog_seconds * 1000))
        except Exception as e:
            self._reset_chat_input_state()
            if hasattr(self, "chat_input") and isValid(self.chat_input):
                self.chat_input.setFocus()
            self._append_chat_bubble(
                "assistant",
                f"⚠️ Error preparing hardware context: {str(e)}",
                source="Sentinel Recovery",
                timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )

    def _reset_chat_input_state(self):
        self._chat_busy = False
        self.chat_worker = None
        if hasattr(self, "btn_chat_send") and isValid(self.btn_chat_send):
            self.btn_chat_send.setEnabled(True)
            self.btn_chat_send.setText("Send 🚀")
        if hasattr(self, "chat_input") and isValid(self.chat_input):
            self.chat_input.setEnabled(True)

    def _on_chat_timeout(self):
        """Restore input while a slow worker finishes with an isolated history."""
        if not self._chat_busy:
            return
        self._reset_chat_input_state()
        if hasattr(self, "chat_input") and isValid(self.chat_input):
            self.chat_input.setFocus()
        self._append_chat_bubble(
            "assistant",
            f"⚠️ Local inference timed out after "
            f"{getattr(self, '_chat_watchdog_seconds', CHAT_WATCHDOG_SECONDS):g}"
            " seconds.\n\n"
            "• Check that the configured LM Studio or Ollama server is running.\n"
            "• Verify that a model is available and "
            "the configured server URL is correct.",
            source="Sentinel Watchdog",
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    def _on_chat_finished(self):
        worker = self.sender()
        self._chat_workers.discard(worker)
        if worker is self.chat_worker:
            self.chat_watchdog.stop()
            self._reset_chat_input_state()
        if worker is not None and isValid(worker):
            worker.deleteLater()

    def _on_chat_response_ready(self, response: dict):
        (
            "Display only the active request; late "
            "timed-out or cleared results are ignored."
        )
        worker = self.sender()
        if worker is not self.chat_worker or worker is None:
            return
        if worker.history_generation != self._chat_history_generation:
            return
        self.chat_watchdog.stop()
        self.chat_engine.history = [turn.copy() for turn in worker.chat_engine.history]
        content = response.get("content", "Diagnostic analysis completed.")
        source = response.get("source", "Sentinel Core")
        timestamp = response.get(
            "timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        self._append_chat_bubble(
            "assistant", content, source=source, timestamp=timestamp
        )

    def _clear_chat_history(self):
        """Clears conversational history and resets chat layout."""
        self._chat_history_generation += 1
        self.chat_watchdog.stop()
        self._reset_chat_input_state()
        if hasattr(self, "chat_engine"):
            self.chat_engine.clear_history()

        # Remove all widgets from chat_layout except trailing stretch
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                # Clear sub-layout items, then delete the layout itself so the
                # bubble row QHBoxLayouts don't leak on every clear.
                lay = item.layout()
                while lay.count():
                    sub = lay.takeAt(0)
                    if sub.widget():
                        sub.widget().deleteLater()
                lay.deleteLater()

        welcome_msg = (
            "Chat history cleared. I am ready for new questions regarding your "
            "detected telemetry, hardware profile, or past gaming sessions."
        )
        self._append_chat_bubble(
            "assistant",
            welcome_msg,
            source="Sentinel Core",
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    def _create_settings_view(self) -> QWidget:
        (
            "View 5: Configuration, Threshold Settings & System Utilities with "
            "responsive scrollable layout."
        )
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setStyleSheet("""
            QScrollArea {
                background-color: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: #08111e;
                width: 10px;
                margin: 0px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical {
                background: #1e293b;
                min-height: 30px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical:hover {
                background: #0284c7;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)

        container = QWidget()
        container.setStyleSheet("background-color: transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(18)

        # Header Title
        header_box = QVBoxLayout()
        header = QLabel("Sentinel Configuration & Settings")
        header.setStyleSheet(
            (
                "font-size: 26px; font-weight: bold; color: "
                "#f8fafc; border: none; background: transparent;"
            )
        )
        subheader = QLabel(
            (
                "Hardware polling rates, sensor drivers, "
                "threshold definitions, and OS startup automation"
            )
        )
        subheader.setStyleSheet(
            (
                "font-size: 13px; color: #8ba0bd; border: none; "
                "background: transparent; padding-bottom: 4px;"
            )
        )
        header_box.addWidget(header)
        header_box.addWidget(subheader)
        layout.addLayout(header_box)

        def create_card(
            card_id: str, title: str, icon: str
        ) -> tuple[QFrame, QGridLayout]:
            card = QFrame()
            card.setObjectName(card_id)
            card.setStyleSheet(f"""
                QFrame#{card_id} {{
                    background-color: #101828;
                    border: 1px solid #243244;
                    border-radius: 12px;
                    padding: 16px;
                }}
                QFrame#{card_id} QLabel {{
                    border: none;
                    background: transparent;
                    padding: 0px;
                }}
            """)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 14, 16, 16)
            card_layout.setSpacing(12)

            title_lbl = QLabel(f"{icon}  {title}")
            title_lbl.setWordWrap(True)
            title_lbl.setStyleSheet(
                (
                    "font-size: 15px; font-weight: 700; color: #f8fafc; "
                    "border-bottom: 1px solid #1e293b; padding-bottom: 8px;"
                )
            )
            card_layout.addWidget(title_lbl)

            grid = QGridLayout()
            grid.setContentsMargins(0, 4, 0, 0)
            grid.setHorizontalSpacing(16)
            grid.setVerticalSpacing(10)
            grid.setColumnStretch(0, 0)
            grid.setColumnStretch(1, 1)
            card_layout.addLayout(grid)

            return card, grid

        def add_row(
            grid: QGridLayout,
            row: int,
            label_text: str,
            val_text: str,
            val_color: str = "#38bdf8",
            is_badge: bool = False,
        ) -> QLabel:
            lbl = QLabel(label_text)
            lbl.setWordWrap(True)
            lbl.setStyleSheet(
                (
                    "font-size: 13px; color: #94a3b8; font-weight: "
                    "500; border: none; background: transparent;"
                )
            )
            lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

            val = QLabel(val_text)
            val.setWordWrap(True)
            if is_badge:
                val.setStyleSheet(
                    (
                        f"font-size: 12px; color: {val_color}; font-weight: 600; "
                        f"background-color: rgba(30, 41, 59, 200); border: 1px solid "
                        f"#334155; border-radius: 4px; padding: 2px 8px;"
                    )
                )
            else:
                val.setStyleSheet(
                    (
                        f"font-size: 13px; color: {val_color}; font-family: monospace; "
                        f"font-weight: 600; border: none; background: transparent;"
                    )
                )
            val.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

            grid.addWidget(lbl, row, 0)
            grid.addWidget(val, row, 1)
            return val

        # Top Row: Hardware Architecture (Left) & AI Engine (Right)
        grid_top = QGridLayout()
        grid_top.setSpacing(16)

        # 1. System & Hardware Architecture Card
        card_sys, grid_sys = create_card(
            "cardSysArch", "System & Hardware Architecture", "🖥️"
        )
        elevated = is_admin()
        self.settings_elevation_val = add_row(
            grid_sys,
            0,
            "Process Elevation:",
            "Administrator (Full Access)" if elevated else "Standard User (Limited)",
            val_color="#34d399" if elevated else "#f59e0b",
            is_badge=True,
        )
        temp_avail = self.latest_metrics.get("cpu", {}).get("temp_available", False)
        self.settings_cpu_driver_val = add_row(
            grid_sys,
            1,
            "CPU Thermal Driver:",
            "Active (LibreHardwareMonitor)"
            if temp_avail
            else "Temperature sensor unavailable",
            val_color="#34d399" if temp_avail else "#f59e0b",
            is_badge=True,
        )
        power_source = str(self.latest_metrics.get("cpu", {}).get("power_source") or "")
        is_wmi_pwr = power_source.startswith("wmi_")
        self.settings_cpu_power_val = add_row(
            grid_sys,
            2,
            "CPU Power Telemetry:",
            f"WMI Sensor ({power_source})"
            if is_wmi_pwr
            else "Estimated TDP (hardware-specific model)",
            val_color="#38bdf8",
        )
        add_row(
            grid_sys,
            3,
            "Hardware profile:",
            "Detected telemetry + optional config.py overrides",
            val_color="#e2e8f0",
        )
        grid_top.addWidget(card_sys, 0, 0)

        self.preferences_widget = PreferencesWidget(self.preferences)
        self.preferences_widget.applied.connect(self._apply_preferences)
        layout.addWidget(self.preferences_widget)

        # 2. Local AI Engine & Diagnostics Card
        card_ai, grid_ai = create_card("cardAiEngine", "Local AI Engine & Triage", "🧠")
        add_row(
            grid_ai,
            0,
            "Inference Engine:",
            f"{self.chat_engine.backend} ({self.chat_engine.model})",
            val_color="#38bdf8",
        )
        add_row(
            grid_ai,
            1,
            "Auto Triage Cooldown:",
            f"{AUTO_DIAG_COOLDOWN_SECONDS} seconds between alerts",
            val_color="#93c5fd",
        )
        add_row(
            grid_ai,
            2,
            "PC Health Matrix:",
            "40% Thermals • 30% RAM/Disk • 30% Headroom",
            val_color="#a7f3d0",
        )
        add_row(
            grid_ai,
            3,
            "Predictive Engine:",
            "Cooling Eff. • Contact Delta • SSD Health",
            val_color="#e2e8f0",
        )
        grid_top.addWidget(card_ai, 0, 1)

        layout.addLayout(grid_top)

        # Middle Row: Telemetry Polling & Database (Left) & Alert Thresholds (Right)
        grid_mid = QGridLayout()
        grid_mid.setSpacing(16)

        # 3. Telemetry & Database Card
        card_db, grid_db = create_card(
            "cardTelemetryDb", "Telemetry & Snapshot Retention", "⏱️"
        )
        self.settings_refresh_val = add_row(
            grid_db,
            0,
            "UI Refresh Interval:",
            f"{self.preferences['refresh_ms']} ms",
            val_color="#38bdf8",
        )
        self.settings_snapshot_val = add_row(
            grid_db,
            1,
            "DB Snapshot Interval:",
            f"{self.preferences['snapshot_ms']} ms",
            val_color="#38bdf8",
        )
        add_row(
            grid_db,
            2,
            "Alert Debounce Window:",
            f"{ALERT_DEBOUNCE_SECONDS} seconds",
            val_color="#93c5fd",
        )
        add_row(grid_db, 3, "Database Path:", str(DATABASE_PATH), val_color="#cbd5e1")
        add_row(
            grid_db,
            4,
            "Snapshot Retention:",
            "7 days (auto-pruned on startup)",
            val_color="#94a3b8",
        )
        grid_mid.addWidget(card_db, 0, 0)

        # 4. Sensor Alert Thresholds Card
        card_thresh, grid_thresh = create_card(
            "cardAlertThresh", "Sensor Alert Thresholds", "🚨"
        )
        add_row(
            grid_thresh,
            0,
            "Editable controls:",
            "CPU, RAM, disk and GPU temperature above",
            val_color="#38bdf8",
        )
        add_row(
            grid_thresh,
            1,
            "Validation:",
            "Warning must be below critical",
            val_color="#93c5fd",
        )
        add_row(
            grid_thresh,
            2,
            "Apply behavior:",
            "Saved locally; applied immediately",
            val_color="#34d399",
        )
        add_row(
            grid_thresh,
            3,
            "CPU thermal alerts:",
            f"Measured temperatures only "
            f"({int(THRESHOLDS.get('cpu_temp_high', 80.0))}°C / "
            f"{int(THRESHOLDS.get('cpu_temp_critical', 90.0))}°C)",
            val_color="#fbbf24",
        )
        add_row(
            grid_thresh,
            4,
            "GPU usage threshold:",
            f"{THRESHOLDS.get('gpu_usage_high')}%",
            val_color="#38bdf8",
        )
        grid_mid.addWidget(card_thresh, 0, 1)

        layout.addLayout(grid_mid)

        # Bottom Row: System Actions (Windows Auto-Start & Hardware Drivers)
        grid_actions = QGridLayout()
        grid_actions.setSpacing(16)

        # 5. Interactive Auto-Start Registration Control
        autostart_ctrl = QFrame()
        autostart_ctrl.setObjectName("cardAutostart")
        autostart_ctrl.setStyleSheet("""
            QFrame#cardAutostart {
                background-color: #101828;
                border: 1px solid #243244;
                border-radius: 12px;
                padding: 16px;
            }
            QFrame#cardAutostart QLabel {
                border: none;
                background: transparent;
                padding: 0px;
            }
        """)
        ctrl_layout = QHBoxLayout(autostart_ctrl)
        ctrl_layout.setContentsMargins(16, 14, 16, 16)
        ctrl_layout.setSpacing(14)

        ctrl_info = QVBoxLayout()
        ctrl_title = QLabel("🚀  Windows Startup Launch")
        ctrl_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f8fafc;")
        ctrl_desc = QLabel(
            "Automatically launch Sentinel AI minimized "
            "to system tray upon Windows login."
        )
        ctrl_desc.setWordWrap(True)
        ctrl_desc.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        self.settings_autostart_status = QLabel(
            "Status: Enabled (Minimized to Tray on Boot)"
            if is_autostart_enabled()
            else "Status: Disabled (Manual Launch Only)"
        )
        self.settings_autostart_status.setStyleSheet(
            "font-size: 12px; color: #34d399; font-weight: 600;"
            if is_autostart_enabled()
            else "font-size: 12px; color: #94a3b8; font-weight: 500;"
        )
        ctrl_info.addWidget(ctrl_title)
        ctrl_info.addWidget(ctrl_desc)
        ctrl_info.addWidget(self.settings_autostart_status)
        ctrl_layout.addLayout(ctrl_info, 1)

        btn_autostart = QPushButton(
            "Disable Auto-Start"
            if is_autostart_enabled()
            else "Enable Auto-Start on Boot"
        )
        btn_autostart.setCursor(Qt.PointingHandCursor)
        btn_autostart.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #38bdf8;
                border: 1px solid #0284c7;
                border-radius: 8px;
                font-size: 13px;
                font-weight: 600;
                padding: 10px 18px;
            }
            QPushButton:hover {
                background-color: #0284c7;
                color: #ffffff;
            }
        """)

        def on_toggle_clicked():
            success, is_on, msg = toggle_autostart(start_minimized=True)
            if not success:
                self.settings_autostart_status.setText(f"Status: Error — {msg}")
                self.settings_autostart_status.setStyleSheet(
                    "font-size: 12px; color: #f59e0b; font-weight: 600;"
                )
                self.send_toast_notification(
                    title="Auto-Start Update Failed",
                    message=msg,
                    icon=QSystemTrayIcon.MessageIcon.Warning,
                )
                return
            if is_on:
                btn_autostart.setText("Disable Auto-Start")
                self.settings_autostart_status.setText(
                    "Status: Enabled (Minimized to Tray on Boot)"
                )
                self.settings_autostart_status.setStyleSheet(
                    "font-size: 12px; color: #34d399; font-weight: 600;"
                )
                self.send_toast_notification(
                    title="Auto-Start Enabled",
                    message=(
                        "Sentinel AI will now start minimized to tray on Windows boot."
                    ),
                    icon=QSystemTrayIcon.MessageIcon.Information,
                )
            else:
                btn_autostart.setText("Enable Auto-Start on Boot")
                self.settings_autostart_status.setText(
                    "Status: Disabled (Manual Launch Only)"
                )
                self.settings_autostart_status.setStyleSheet(
                    "font-size: 12px; color: #94a3b8; font-weight: 500;"
                )
                self.send_toast_notification(
                    title="Auto-Start Disabled",
                    message="Sentinel AI removed from Windows startup registry.",
                    icon=QSystemTrayIcon.MessageIcon.Information,
                )

        btn_autostart.clicked.connect(on_toggle_clicked)
        ctrl_layout.addWidget(btn_autostart, 0, Qt.AlignVCenter | Qt.AlignRight)
        grid_actions.addWidget(autostart_ctrl, 0, 0)

        # 6. Hardware Drivers & Firmware Management Card
        drivers_ctrl = QFrame()
        drivers_ctrl.setObjectName("cardDrivers")
        drivers_ctrl.setStyleSheet("""
            QFrame#cardDrivers {
                background-color: #101828;
                border: 1px solid #243244;
                border-radius: 12px;
                padding: 16px;
            }
            QFrame#cardDrivers QLabel {
                border: none;
                background: transparent;
                padding: 0px;
            }
        """)
        drv_layout = QHBoxLayout(drivers_ctrl)
        drv_layout.setContentsMargins(16, 14, 16, 16)
        drv_layout.setSpacing(14)

        drv_info = QVBoxLayout()
        drv_title = QLabel("🧰  Hardware Drivers & Firmware")
        drv_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f8fafc;")
        drv_desc = QLabel(
            "Audit installed device drivers and scan Plug and Play hardware."
        )
        drv_desc.setStyleSheet("font-size: 13px; color: #8ba0bd;")
        drv_status = QLabel("Audit: Ready • Device Manager & PnP rescan available")
        drv_status.setStyleSheet("font-size: 12px; color: #38bdf8; font-weight: 500;")
        drv_info.addWidget(drv_title)
        drv_info.addWidget(drv_desc)
        drv_info.addWidget(drv_status)
        drv_layout.addLayout(drv_info, 1)

        btn_open_drivers = QPushButton("Audit Drivers 🧰")
        btn_open_drivers.setCursor(Qt.PointingHandCursor)
        btn_open_drivers.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                color: #38bdf8;
                border: 1px solid #0284c7;
                border-radius: 8px;
                font-size: 13px;
                font-weight: 600;
                padding: 10px 18px;
            }
            QPushButton:hover { background-color: #0284c7; color: #ffffff; }
        """)
        btn_open_drivers.clicked.connect(self._show_drivers_dialog)
        drv_layout.addWidget(btn_open_drivers, 0, Qt.AlignVCenter | Qt.AlignRight)
        grid_actions.addWidget(drivers_ctrl, 0, 1)

        layout.addLayout(grid_actions)
        layout.addStretch()

        scroll.setWidget(container)
        return scroll

    def _run_action(self, button, action, callback):
        if isValid(button):
            button.setEnabled(False)
        worker = ActionWorker(action, self)
        self._actions.append(worker)

        def on_result(result):
            if button is None or isValid(button):
                callback(result)

        def finished():
            try:
                if isValid(button):
                    button.setEnabled(True)
            finally:
                if worker in self._actions:
                    self._actions.remove(worker)
                if isValid(worker):
                    worker.deleteLater()

        worker.result_ready.connect(on_result)
        worker.finished.connect(finished)
        worker.start()

    def _on_stress_active(self, active):
        from sensors.cpu import set_fast_poll

        set_fast_poll(active)
        self.worker.poll_interval = (
            1.0 if active else self.preferences["refresh_ms"] / 1000
        )

    def _apply_preferences(self, settings):
        self.preferences = settings
        THRESHOLDS.update(settings["thresholds"])
        self.settings_refresh_val.setText(
            f"{settings['refresh_ms']} ms (1s during compute tests)"
        )
        self.settings_snapshot_val.setText(f"{settings['snapshot_ms']} ms")
        if hasattr(self, "worker"):
            self.worker.poll_interval = (
                1.0 if self.stress_lab.running else settings["refresh_ms"] / 1000
            )
            self.worker.db_interval = settings["snapshot_ms"] / 1000
        if hasattr(self, "stress_lab"):
            self.stress_lab.apply_settings(settings)

    def _create_tray_icon(self) -> QIcon:
        (
            "Load app icon or dynamically generate "
            "an antialiased high-contrast shield icon."
        )
        # Resilient path resolution for source code and PyInstaller frozen bundles
        possible_paths = [
            Path(getattr(sys, "_MEIPASS", "")) / "assets" / "sentinel.ico",
            Path(sys.executable).resolve().parent / "assets" / "sentinel.ico",
            Path(__file__).resolve().parent.parent / "assets" / "sentinel.ico",
        ]
        for p in possible_paths:
            if p and p.exists():
                return QIcon(str(p))

        # Dynamically render a clean vector-like tray icon (32x32)
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#0284c7"))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(4, 4, 24, 24, 6, 6)
        painter.setBrush(QColor("#38bdf8"))
        painter.drawEllipse(10, 10, 12, 12)
        painter.end()
        return QIcon(pixmap)

    def _setup_system_tray(self):
        "Initialize PySide6 QSystemTrayIcon with context menu and notification hooks."
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray_icon = QSystemTrayIcon(self._create_tray_icon(), self)
        self.tray_icon.setToolTip(
            "Sentinel AI - Hardware Telemetry & Threat Protection"
        )

        # Context Menu
        tray_menu = QMenu()
        tray_menu.setStyleSheet("""
            QMenu {
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #1f2937;
                border-radius: 8px;
                padding: 4px;
            }
            QMenu::item {
                padding: 8px 20px;
                border-radius: 4px;
                font-size: 13px;
            }
            QMenu::item:selected {
                background-color: #1e293b;
                color: #38bdf8;
            }
            QMenu::separator {
                height: 1px;
                background-color: #1f2937;
                margin: 4px 8px;
            }
        """)

        action_show = QAction("Open Dashboard", self)
        action_show.triggered.connect(self._restore_from_tray)
        tray_menu.addAction(action_show)

        action_diag = QAction("⚡ Run AI Diagnostics", self)
        action_diag.triggered.connect(
            lambda: self.trigger_ai_diagnostics(auto_triggered=False)
        )
        tray_menu.addAction(action_diag)

        tray_menu.addSeparator()

        action_quit = QAction("Exit Sentinel AI", self)
        action_quit.triggered.connect(self._force_exit)
        tray_menu.addAction(action_quit)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _on_tray_activated(self, reason):
        """Toggle window visibility when user clicks tray icon."""
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible():
                if self.isMinimized():
                    self.showNormal()
                    self.activateWindow()
                else:
                    self.hide()
            else:
                self._restore_from_tray()

    def _restore_from_tray(self):
        """Restores and focuses the main dashboard window from tray."""
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def send_toast_notification(
        self,
        title: str,
        message: str,
        icon: QSystemTrayIcon.MessageIcon = QSystemTrayIcon.MessageIcon.Critical,
    ):
        """Dispatches native Windows desktop notification via QSystemTrayIcon."""
        if hasattr(self, "tray_icon") and self.tray_icon and self.tray_icon.isVisible():
            self.tray_icon.showMessage(title, message, icon, 5000)

    def _handle_alert_notification(
        self, metric_key: str, message: str, state: AlertState
    ):
        """Callback triggered by AlertManager on critical threshold transitions."""

        if state == AlertState.CRITICAL:
            self.send_toast_notification(
                title="🚨 Sentinel AI - Critical Hardware Alert",
                message=message,
                icon=QSystemTrayIcon.MessageIcon.Critical,
            )

    def _force_exit(self):
        """Completely terminates Sentinel AI and background polling threads."""
        self._is_quitting = True
        if self.close():
            if hasattr(self, "tray_icon") and self.tray_icon:
                self.tray_icon.hide()
            QApplication.quit()

    def _update_sensor_warning(
        self, temp_available: bool, estimated: bool, elevated: bool
    ):
        self.sensor_warning_banner.setVisible(estimated or not temp_available)
        self.btn_elevate.setVisible(os.name == "nt" and not elevated)
        if elevated:
            self.sensor_warning_label.setText(
                (
                    "⚠️ CPU temperature is estimated or unavailable. Administrator "
                    "access is active; start LibreHardwareMonitor to provide sensor "
                    "measurements."
                )
            )
        else:
            self.sensor_warning_label.setText(
                (
                    "⚠️ CPU temperature is estimated or unavailable. On Windows, a "
                    "running LibreHardwareMonitor instance and administrator access "
                    "may provide measurements."
                )
            )

    def changeEvent(self, event):
        """Intercept minimize event to tuck application silently into system tray."""
        if event.type() == event.Type.WindowStateChange:
            if (
                self.isMinimized()
                and hasattr(self, "tray_icon")
                and self.tray_icon
                and self.tray_icon.isVisible()
            ):
                self.hide()
                event.accept()
                return
        super().changeEvent(event)

    def closeEvent(self, event):
        "Minimize to system tray on window close, keeping background telemetry running."
        self.stress_lab.stop("Stopped on window close")
        if (
            hasattr(self, "tray_icon")
            and self.tray_icon
            and self.tray_icon.isVisible()
            and not self._is_quitting
        ):
            self.hide()
            if not self._tray_notice_shown:
                self.send_toast_notification(
                    title="Sentinel AI Background Monitoring",
                    message=(
                        "Sentinel AI is running in the background. Continuous "
                        "telemetry, database logging, and AI triage remain active."
                    ),
                    icon=QSystemTrayIcon.MessageIcon.Information,
                )
                self._tray_notice_shown = True
            event.ignore()
            return

        self.hide()
        if hasattr(self, "tray_icon") and self.tray_icon:
            self.tray_icon.hide()
        if hasattr(self, "chat_watchdog"):
            self.chat_watchdog.stop()

        first_close = not self._shutdown_started
        if first_close:
            self._shutdown_started = True
            self._shutdown_deadline = time.monotonic() + 5.0
            self.worker.stop()
            for action in list(self._actions):
                if isValid(action) and action.isRunning():
                    action.wait(2000)
            # Shut down background inference workers.  Neither worker runs a Qt
            # event loop, so quit() is a no-op for them — request abort, drop
            # the result signals so nothing lands on torn-down slots, then wait
            # with a short bound so a hung local model can't freeze the exit path.
            if (
                self.diag_worker
                and isValid(self.diag_worker)
                and self.diag_worker.isRunning()
            ):
                try:
                    self.diag_worker.abort()
                except Exception:
                    pass
                try:
                    self.diag_worker.diagnostics_ready.disconnect(
                        self._on_diagnostics_completed
                    )
                except Exception:
                    pass
                self.diag_worker.wait(500)
            # Retain every timed-out worker until it exits; QThread destruction
            # while running can abort the process.
            for chat_worker in list(self._chat_workers):
                if isValid(chat_worker) and chat_worker.isRunning():
                    if hasattr(chat_worker, "abort"):
                        try:
                            chat_worker.abort()
                        except Exception:
                            pass
                    try:
                        chat_worker.response_ready.disconnect(
                            self._on_chat_response_ready
                        )
                    except Exception:
                        pass
                    chat_worker.wait(100)

        still_running = (
            self.worker.isRunning()
            or any(isValid(a) and a.isRunning() for a in list(self._actions))
            or (
                self.diag_worker is not None
                and isValid(self.diag_worker)
                and self.diag_worker.isRunning()
            )
            or any(isValid(w) and w.isRunning() for w in list(self._chat_workers))
        )
        if still_running and time.monotonic() < self._shutdown_deadline:
            # Keep Python/Qt owners alive until finite inference calls return.
            # Destroying a running QThread can abort the entire process.
            self._is_quitting = True
            event.ignore()
            QTimer.singleShot(150, self._force_exit)
            return
        event.accept()

    def push_alert(self, alert_key: str, text: str, severity: str = "info"):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry_text = f"{ts} • {text}"
        log_text = f"[{severity.upper()}] {ts} - {text}"

        # Insert to Overview panel widgets
        _capped_insert(self.alerts_list, make_list_item(entry_text, severity))
        _capped_insert(self.timeline_list, make_list_item(entry_text, severity))
        _capped_insert(self.log_list, make_list_item(log_text))

        # Insert to Full View lists
        if hasattr(self, "threats_full_list"):
            _capped_insert(self.threats_full_list, make_list_item(entry_text, severity))
        if hasattr(self, "logs_full_list"):
            _capped_insert(self.logs_full_list, make_list_item(log_text))
        if hasattr(self, "alerts_full_list"):
            _capped_insert(self.alerts_full_list, make_list_item(entry_text, severity))

        self.alert_counter += 1
        self.alert_count.setText(f"Alerts: {self.alert_counter}")

        # Persist alert to SQLite
        try:
            self.db_manager.insert_alert(alert_key, severity, text)
        except Exception:
            pass

    def _on_game_session_started(self, game_title: str):
        if hasattr(self, "btn_game_mode") and self.btn_game_mode:
            self.btn_game_mode.setText(f"🎮 Active: {game_title}")
            self.btn_game_mode.setStyleSheet("""
                QPushButton {
                    background-color: #581c87;
                    color: #e9d5ff;
                    border: 1px solid #a855f7;
                    border-radius: 6px;
                    padding: 6px 12px;
                    font-size: 12px;
                    font-weight: 700;
                }
                QPushButton:hover { background-color: #7e22ce; color: #ffffff; }
            """)
        self.send_toast_notification(
            title="🎮 Game Mode Engaged",
            message=(
                f"{game_title} active. DND notification "
                f"suppression & session logging enabled."
            ),
            icon=QSystemTrayIcon.MessageIcon.Information,
        )
        if hasattr(self, "status"):
            self.status.setText(f"🎮 Game Mode Active: {game_title} • DND Enabled")

    def _on_game_session_ended(self, summary):
        if hasattr(self, "btn_game_mode") and self.btn_game_mode:
            self.btn_game_mode.setText("🎮 Toggle Game Mode")
            self.btn_game_mode.setStyleSheet("""
                QPushButton {
                    background-color: #1e293b;
                    color: #a78bfa;
                    border: 1px solid #7c3aed;
                    border-radius: 6px;
                    padding: 6px 12px;
                    font-size: 12px;
                    font-weight: 600;
                }
                QPushButton:hover { background-color: #7c3aed; color: #ffffff; }
            """)
        if summary:
            self.send_toast_notification(
                title="🏁 Game Session Concluded",
                message=(
                    f"{summary.game_title} ({summary.duration_formatted}): "
                    f"Peak GPU {summary.max_gpu_temp}°C, "
                    f"Peak CPU {summary.max_cpu_temp}°C, "
                    f"Throttle Events {summary.throttle_incidents}."
                ),
                icon=QSystemTrayIcon.MessageIcon.Information,
            )
        if hasattr(self, "status"):
            self.status.setText("Sentinel AI: Real-time telemetry monitoring active")

    def _toggle_game_mode(self):
        if hasattr(self, "game_mode_mgr"):
            self.game_mode_mgr.toggle_manual_mode()

    def _evaluate_alerts_and_health(self, data: dict, update_widgets: bool):
        """Runs threshold alerting, health scoring, and auto-diagnostics.

        Called on every telemetry tick — including while the window is hidden
        in the system tray — so background monitoring never silently stops
        alerting.  Widget text updates are skipped when `update_widgets` is
        False; the underlying state (alert manager, DB log, toasts) still runs.
        """
        cpu = data.get("cpu", {})
        ram = data.get("ram", {})
        disk = data.get("disk", {})
        gpu = data.get("gpu", {})

        cpu_usage = cpu.get("usage")
        ram_pct = ram.get("percent")
        disk_pct = disk.get("percent")
        cpu_temp = _num(cpu, "temperature", 0.0)
        gpu_available = bool(gpu.get("available"))
        gpu_temp = _num(gpu, "temperature", 0.0) if gpu_available else 0.0
        gpu_usage = gpu.get("usage") if gpu_available else 0.0

        # Weighted PC Health Score
        try:
            health = calculate_health_score(data)
            self.latest_health = health
            if update_widgets and hasattr(self, "system_health"):
                self.system_health.setText(
                    f"Health: {health['total_score']}/100 ({health['status']})"
                    + (
                        " • thermals incomplete"
                        if not health["thermal_complete"]
                        else ""
                    )
                )
                self.system_health.setStyleSheet(
                    (
                        f"font-size: 13px; font-weight: 600; color: "
                        f"{health['color']}; padding-right: 10px;"
                    )
                )
        except Exception:
            pass

        # Edge-Triggered Alert Evaluations
        evaluations = [
            (
                "disk",
                disk_pct,
                THRESHOLDS.get("disk_high", 85.0),
                THRESHOLDS.get("disk_critical", 92.0),
            ),
            (
                "cpu",
                cpu_usage,
                THRESHOLDS.get("cpu_high", 80.0),
                THRESHOLDS.get("cpu_critical", 90.0),
            ),
            (
                "ram",
                ram_pct,
                THRESHOLDS.get("ram_high", 80.0),
                THRESHOLDS.get("ram_critical", 90.0),
            ),
        ]
        if (
            cpu_temp > 0
            and cpu.get("temp_available")
            and not cpu.get("is_estimated_temp")
        ):
            evaluations.append(
                (
                    "cpu_temp",
                    cpu_temp,
                    THRESHOLDS.get("cpu_temp_high", 80.0),
                    THRESHOLDS.get("cpu_temp_critical", 90.0),
                )
            )
        gpu_sampled_at = gpu.get("sampled_monotonic")
        gpu_sample_age = (
            time.monotonic() - gpu_sampled_at
            if isinstance(gpu_sampled_at, (int, float))
            and math.isfinite(gpu_sampled_at)
            else float("inf")
        )
        refresh_s = self.preferences.get("refresh_ms", UI_REFRESH_INTERVAL_MS) / 1000.0
        max_gpu_age = (
            max(refresh_s + 5.0, 7.5)
            if (gpu.get("is_cached") or gpu.get("source") == "gpustat")
            else max(refresh_s * 1.5, 2.5)
        )
        gpu_reading_fresh = 0 <= gpu_sample_age <= max_gpu_age
        if gpu_available and gpu_temp > 0 and gpu_reading_fresh:
            evaluations.append(
                (
                    "gpu_temp",
                    gpu_temp,
                    THRESHOLDS.get("gpu_temp_high", 75.0),
                    THRESHOLDS.get("gpu_temp_critical", 85.0),
                )
            )
        if gpu_available:
            evaluations.append(
                (
                    "gpu_usage",
                    gpu_usage,
                    THRESHOLDS.get("gpu_usage_high", 90.0),
                    95.0,
                )
            )

        for metric, val, warn, crit in evaluations:
            changed, state, msg = self.alert_manager.evaluate(metric, val, warn, crit)
            if changed and msg:
                severity = (
                    "critical"
                    if state == AlertState.CRITICAL
                    else ("warning" if state == AlertState.WARNING else "info")
                )
                self.push_alert(metric, msg, severity)

                # Automated AI diagnostics triggered on critical excursion
                if state == AlertState.CRITICAL:
                    self._check_and_trigger_auto_diagnostics(metric, msg)

    def handle_metrics_update(self, data: dict):
        self.latest_metrics = data
        window_visible = not (self.isMinimized() or not self.isVisible())

        # --- Always-on background monitoring: game mode, storage cache, alert
        # evaluation, health scoring, and auto-diagnostics run on every tick,
        # even when the window is minimized to the tray.  Only widget drawing
        # is skipped while hidden.
        if hasattr(self, "game_mode_mgr"):
            self.game_mode_mgr.poll_detection(data)
            if self.game_mode_mgr.is_active:
                self.game_mode_mgr.sample_telemetry(data)

        # Slow SMART reads run on the telemetry thread, never the Qt event loop.
        self._last_storage_health = data.get(
            "storage_health", self._last_storage_health
        )
        self.stress_lab.update_metrics(data)

        self._evaluate_alerts_and_health(data, update_widgets=window_visible)

        if not window_visible:
            # Skip GUI drawing overhead while hidden; monitoring continues above.
            return

        if self.stack.currentIndex() == 7:
            self._refresh_process_table(data.get("processes", {}))

        # Live update settings view indicators if active
        if hasattr(self, "settings_cpu_driver_val") and self.settings_cpu_driver_val:
            temp_avail = data.get("cpu", {}).get("temp_available", False)
            is_estimated = data.get("cpu", {}).get("is_estimated_temp", False)
            if temp_avail and not is_estimated:
                driver_status = (
                    f"Measured ({data.get('cpu', {}).get('temp_source', 'sensor')})"
                )
            elif is_estimated:
                driver_status = "Estimated • hardware-specific model"
            else:
                driver_status = "Temperature sensor unavailable"
            self.settings_cpu_driver_val.setText(driver_status)
            self.settings_cpu_driver_val.setStyleSheet(
                (
                    "font-size: 12px; color: #34d399; font-weight: 600; "
                    "background-color: rgba(30, 41, 59, 200); border: 1px solid "
                    "#334155; border-radius: 4px; padding: 2px 8px;"
                )
                if temp_avail
                else (
                    "font-size: 12px; color: #f59e0b; font-weight: 600; "
                    "background-color: rgba(30, 41, 59, 200); border: 1px solid "
                    "#334155; border-radius: 4px; padding: 2px 8px;"
                )
            )

        if hasattr(self, "settings_cpu_power_val") and self.settings_cpu_power_val:
            power_source = str(data.get("cpu", {}).get("power_source") or "")
            if power_source.startswith("wmi_"):
                power_label = f"WMI Sensor ({power_source})"
            elif power_source == "unavailable":
                power_label = "Power telemetry unavailable"
            else:
                power_label = "Estimated TDP (hardware-specific model)"
            self.settings_cpu_power_val.setText(power_label)

        # Predictive Hardware Failure Analysis
        if hasattr(self, "predictive_engine") and hasattr(self, "lbl_pred_cooling"):
            try:
                pa = self.predictive_engine.evaluate_system(
                    data, self._last_storage_health
                )
                c_text = (
                    (
                        f"Cooling reference: {pa.cooling_efficiency_percent}%\nθ = "
                        f"{pa.cpu_thermal_resistance:.3f} °C/W • {pa.cpu_health_status}"
                    )
                    if pa.cooling_efficiency_percent is not None
                    else (
                        "Cooling assessment unavailable\nMeasured "
                        "temperature and sustained power required"
                    )
                )
                h_text = (
                    f"GPU hotspot spread: "
                    f"+{pa.gpu_hotspot_delta:.1f}°C\n{pa.gpu_contact_status}"
                    if pa.gpu_hotspot_delta is not None
                    else "GPU hotspot unavailable\nMeasured hotspot sensor required"
                )
                health_text = (
                    f"{pa.ssd_health_percent:.1f}%"
                    if pa.ssd_health_percent is not None
                    else "Unavailable"
                )
                years_text = (
                    f"~{pa.ssd_estimated_years_remaining:.1f} years (rough)"
                    if pa.ssd_estimated_years_remaining is not None
                    else "Unavailable"
                )
                s_text = (
                    f"💾 Storage SMART Health: {health_text}\nEst. "
                    f"lifespan: {years_text} • {pa.ssd_wear_status}"
                )
                self.lbl_pred_cooling.setText(c_text)
                self.lbl_pred_hotspot.setText(h_text)
                self.lbl_pred_ssd.setText(s_text)
                self.lbl_pred_advisory.setText(
                    f"💡 Diagnostic Advisory: {pa.predictive_advisory}"
                )
            except Exception:
                pass

        cpu = data.get("cpu", {})
        ram = data.get("ram", {})
        disk = data.get("disk", {})
        gpu = data.get("gpu", {})
        net = data.get("network", {})

        # CPU Card (Updated with Temperature and Power Consumption)
        cpu_usage = _num(cpu, "usage", 0.0)
        cpu_freq = _num(cpu, "frequency", 0.0)
        cpu_temp = _num(cpu, "temperature", 0.0)
        cpu_power = _num(cpu, "power_watts", 0.0)
        temp_avail = cpu.get("temp_available", False)
        is_elevated = cpu.get("is_elevated", True)
        is_estimated = cpu.get(
            "is_estimated_temp", cpu.get("temp_source") == "estimated_thermal_model"
        )

        # Dynamic Sensor Warning Banner visibility
        if hasattr(self, "sensor_warning_banner") and self.sensor_warning_banner:
            self._update_sensor_warning(temp_avail, is_estimated, is_elevated)

        if temp_avail and not is_estimated:
            temp_str = f" • {cpu_temp:.0f}°C"
        elif is_estimated:
            temp_str = f" • ~{cpu_temp:.0f}°C (Est)"
        elif not is_elevated:
            temp_str = " • Temp: Elevate"
        else:
            temp_str = ""

        power_est = (
            "~" if str(cpu.get("power_source") or "").startswith("estimated") else ""
        )
        power_str = f" • {power_est}{cpu_power:.0f}W" if cpu_power > 0 else ""
        self.cards["CPU"].set_value(
            f"Usage: {cpu_usage:.1f}%\nFreq: {cpu_freq:.0f} MHz{temp_str}{power_str}",
            cpu_usage,
            cpu_temp if temp_avail else None,
        )

        # RAM Card
        ram_used_gb = _num(ram, "used", 0.0) / (1024**3)
        ram_total_gb = _num(ram, "total", 0.0) / (1024**3)
        ram_pct = _num(ram, "percent", 0.0)
        self.cards["RAM"].set_value(
            (
                f"Used: {ram_used_gb:.1f} GB\nTotal: "
                f"{ram_total_gb:.1f} GB\nPercent: {ram_pct:.1f}%"
            ),
            ram_pct,
        )

        # Disk Card
        disk_used_gb = _num(disk, "used", 0.0) / (1024**3)
        disk_total_gb = _num(disk, "total", 0.0) / (1024**3)
        disk_pct = _num(disk, "percent", 0.0)
        mount = disk.get("mount") or "/"
        self.cards["Disk"].set_value(
            f"Drive: {mount}\nUsed: {disk_used_gb:.1f} "
            f"GB\nTotal: {disk_total_gb:.1f} GB",
            disk_pct,
        )

        # GPU Card
        gpu_usage = 0.0
        gpu_temp = 0.0
        if gpu.get("available"):
            gpu_usage = _num(gpu, "usage", 0.0)
            vram_used_gb = _num(gpu, "vram_used", 0.0) / (1024**3)
            vram_total_gb = _num(gpu, "vram_total", 0.0) / (1024**3)
            power = _num(gpu, "power_watts", 0.0)
            gpu_temp = _num(gpu, "temperature", 0.0)
            self.cards["GPU"].set_value(
                f"{gpu.get('name') or 'GPU'}\nUsage: {gpu_usage:.0f}% • Temp: "
                f"{gpu_temp:.0f}°C\nVRAM: {vram_used_gb:.1f}/{vram_total_gb:.1f} "
                f"GB • {power:.0f}W",
                gpu_usage,
                gpu_temp,
            )
        else:
            self.cards["GPU"].set_value(f"{gpu.get('name') or 'Unavailable'}", 0.0)
        # Network Card
        net_avail = net.get("available", False)
        if net_avail:
            up_mbps = _num(net, "upload_speed_bps", 0.0) * 8 / 1_000_000
            down_mbps = _num(net, "download_speed_bps", 0.0) * 8 / 1_000_000
            self.cards["Network"].set_value(
                f"Up: {up_mbps:.1f} Mbps\nDown: {down_mbps:.1f} Mbps"
            )
        else:
            self.cards["Network"].set_value("N/A")

        # Live Chart Feed
        self.chart.add_snapshot(cpu_usage, ram_pct, gpu_usage)

        self.status.setText(
            (
                f"Status: Monitoring active • Refreshed: "
                f"{datetime.now().strftime('%H:%M:%S')}"
            )
        )


def main():
    app = QApplication(sys.argv)
    start_minimized = "--minimized" in sys.argv or "--tray" in sys.argv
    window = SentinelDashboard()
    if not (start_minimized and QSystemTrayIcon.isSystemTrayAvailable()):
        window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

