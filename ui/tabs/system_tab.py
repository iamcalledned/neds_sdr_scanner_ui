from __future__ import annotations

import json
import os
import socket
import subprocess
from dataclasses import dataclass
from typing import List, Tuple

from PyQt6 import QtWidgets, QtCore, QtGui


@dataclass(frozen=True)
class ServiceDef:
    unit: str
    label: str


SERVICES: List[ServiceDef] = [
    ServiceDef("scanner-mcp.service", "MCP Server"),
    ServiceDef("scanner-recorder.service", "Recorder"),
    ServiceDef("scanner-transcriber.service", "Transcriber Listener"),
    ServiceDef("rtl_tcp@12000.service", "BPD, MPD, FRNKFD"),
    ServiceDef("rtl_tcp@12001.service", "BFD, HFD"),
    ServiceDef("rtl_tcp@12002.service", "HPD, BLKFD"),
    ServiceDef("rtl_tcp@12003.service", "MFD, MNDFD"),
    ServiceDef("rtl_tcp@12004.service", "MNDPD, BLKPD"),
    ServiceDef("scanner-websocket.service", "Websocket Server"),
]

TRANSCRIBER_ENV_FILE = "/home/ned/Documents/neds_scanner_radio_full_pipeline_with_git/transcriber/.env"
MODEL_CATALOG_FILE = "/home/ned/Documents/neds_scanner_radio_full_pipeline_with_git/transcriber/model_catalog.json"


def _run(cmd: list[str], timeout: int | None = None) -> tuple[int, str]:
    p = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
        check=False,
    )
    return p.returncode, (p.stdout or "").rstrip()


def _tcp_check(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _redis_ping() -> bool:
    code, out = _run(["redis-cli", "-u", "redis://127.0.0.1:6379/0", "PING"], timeout=2)
    return code == 0 and "PONG" in out


def _gpu_mem() -> str:
    code, out = _run(
        [
            "nvidia-smi",
            "--query-gpu=memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ],
        timeout=2,
    )
    if code != 0 or not out.strip():
        return "n/a"
    first = out.splitlines()[0].strip()
    parts = [p.strip() for p in first.split(",")]
    if len(parts) != 2:
        return "n/a"
    return f"{parts[0]} MiB / {parts[1]} MiB"


def _systemctl_show(unit: str) -> dict[str, str]:
    props = [
        "ActiveState",
        "SubState",
        "ExecMainPID",
        "MainPID",
        "ExecMainStartTimestamp",
    ]
    code, out = _run(["systemctl", "--user", "show", unit, "--property=" + ",".join(props)])
    data: dict[str, str] = {}
    if code != 0:
        return {
            "ActiveState": "unknown",
            "SubState": "unknown",
            "ExecMainPID": "",
            "MainPID": "",
            "ExecMainStartTimestamp": "",
        }
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k] = v
    return data


def _systemctl_action(unit: str, verb: str) -> tuple[bool, str]:
    code, out = _run(["systemctl", "--user", verb, unit], timeout=5)
    if code == 0:
        return True, f"{verb} {unit}: OK"
    return False, f"{verb} {unit}: FAILED\n{out}"


def _journal_tail(unit: str, lines: int = 250) -> str:
    _, out = _run(
        [
            "journalctl",
            "--user",
            "-u",
            unit,
            "-n",
            str(lines),
            "--no-pager",
            "--output=short",
        ],
        timeout=4,
    )
    return out


def _get_available_models() -> list[str]:
    try:
        with open(MODEL_CATALOG_FILE, "r", encoding="utf-8") as f:
            cat = json.load(f)
        return list(cat.get("models", {}).keys())
    except Exception:
        return []


def _read_env_settings() -> tuple[str, bool, list[str], bool]:
    default_model = ""
    default_enabled = False
    secondary_models: list[str] = []
    secondary_enabled = False

    if not os.path.exists(TRANSCRIBER_ENV_FILE):
        return default_model, default_enabled, secondary_models, secondary_enabled

    with open(TRANSCRIBER_ENV_FILE, "r", encoding="utf-8") as f:
        for line in f:
            sline = line.strip()
            if sline.startswith("DEFAULT_MODEL_KEY="):
                default_enabled = True
                default_model = sline.split("=", 1)[1].strip()
            elif sline.startswith("#DEFAULT_MODEL_KEY=") or sline.startswith("# DEFAULT_MODEL_KEY="):
                default_enabled = False
                default_model = sline.split("=", 1)[1].strip()
            elif sline.startswith("SECONDARY_MODELS="):
                secondary_enabled = True
                val = sline.split("=", 1)[1].strip()
                secondary_models = [x.strip() for x in val.split(",") if x.strip()] if val else []
            elif sline.startswith("#SECONDARY_MODELS=") or sline.startswith("# SECONDARY_MODELS="):
                secondary_enabled = False
                val = sline.split("=", 1)[1].strip()
                secondary_models = [x.strip() for x in val.split(",") if x.strip()] if val else []

    return default_model, default_enabled, secondary_models, secondary_enabled


def _update_transcriber_env(default_model: str, default_enabled: bool, secondary_models_str: str, secondary_enabled: bool) -> bool:
    if not os.path.exists(TRANSCRIBER_ENV_FILE):
        lines: list[str] = []
    else:
        with open(TRANSCRIBER_ENV_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()

    out: list[str] = []
    found_default = False
    found_secondary = False

    for line in lines:
        sline = line.strip()
        if sline.startswith("DEFAULT_MODEL_KEY=") or sline.startswith("#DEFAULT_MODEL_KEY=") or sline.startswith("# DEFAULT_MODEL_KEY="):
            out.append(f"{'' if default_enabled else '# '}DEFAULT_MODEL_KEY={default_model}\n")
            found_default = True
            continue

        if sline.startswith("SECONDARY_MODELS=") or sline.startswith("#SECONDARY_MODELS=") or sline.startswith("# SECONDARY_MODELS="):
            out.append(f"{'' if secondary_enabled else '# '}SECONDARY_MODELS={secondary_models_str}\n")
            found_secondary = True
            continue

        out.append(line)

    if not found_default:
        out.append(f"{'' if default_enabled else '# '}DEFAULT_MODEL_KEY={default_model}\n")
    if not found_secondary:
        out.append(f"{'' if secondary_enabled else '# '}SECONDARY_MODELS={secondary_models_str}\n")

    try:
        with open(TRANSCRIBER_ENV_FILE, "w", encoding="utf-8") as f:
            f.writelines(out)
        return True
    except Exception:
        return False


class SystemTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self._services = SERVICES
        self._selected_unit = self._services[0].unit if self._services else ""
        self._follow_logs = True

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(8)

        title = QtWidgets.QLabel("Scanner Command Center")
        title.setStyleSheet("font-size:16px; font-weight:700; letter-spacing:0.5px;")
        root.addWidget(title)

        top_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        top_split.setChildrenCollapsible(False)
        root.addWidget(top_split, 1)

        # Left: service table
        left_card = QtWidgets.QFrame()
        left_card.setObjectName("systemCard")
        left = QtWidgets.QVBoxLayout(left_card)
        left.setContentsMargins(8, 8, 8, 8)
        left.addWidget(QtWidgets.QLabel("Services"))
        self.service_table = QtWidgets.QTableWidget(0, 5)
        self.service_table.setHorizontalHeaderLabels(["Service", "Active", "Sub", "PID", "Since"])
        self.service_table.horizontalHeader().setStretchLastSection(True)
        self.service_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.service_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.service_table.itemSelectionChanged.connect(self._on_service_selected)
        self.service_table.setAlternatingRowColors(True)
        self.service_table.verticalHeader().setVisible(False)
        left.addWidget(self.service_table)
        top_split.addWidget(left_card)

        # Right: health + actions
        right_card = QtWidgets.QFrame()
        right_card.setObjectName("systemCard")
        right = QtWidgets.QVBoxLayout(right_card)
        right.setContentsMargins(8, 8, 8, 8)
        right.addWidget(QtWidgets.QLabel("Health"))

        self.health_box = QtWidgets.QPlainTextEdit()
        self.health_box.setReadOnly(True)
        self.health_box.setMaximumHeight(150)
        right.addWidget(self.health_box)

        actions = QtWidgets.QGridLayout()

        self.btn_start = QtWidgets.QPushButton("Start Selected")
        self.btn_stop = QtWidgets.QPushButton("Stop Selected")
        self.btn_restart = QtWidgets.QPushButton("Restart Selected")
        self.btn_start_all = QtWidgets.QPushButton("Start All")
        self.btn_stop_all = QtWidgets.QPushButton("Stop All")
        self.btn_restart_all = QtWidgets.QPushButton("Restart All")
        self.btn_refresh = QtWidgets.QPushButton("Refresh")

        self.btn_start.clicked.connect(lambda: self._act_selected("start"))
        self.btn_stop.clicked.connect(lambda: self._act_selected("stop"))
        self.btn_restart.clicked.connect(lambda: self._act_selected("restart"))
        self.btn_start_all.clicked.connect(lambda: self._act_all("start"))
        self.btn_stop_all.clicked.connect(lambda: self._act_all("stop"))
        self.btn_restart_all.clicked.connect(lambda: self._act_all("restart"))
        self.btn_refresh.clicked.connect(self.refresh_all)

        actions.addWidget(self.btn_start, 0, 0)
        actions.addWidget(self.btn_stop, 0, 1)
        actions.addWidget(self.btn_restart, 0, 2)
        actions.addWidget(self.btn_start_all, 1, 0)
        actions.addWidget(self.btn_stop_all, 1, 1)
        actions.addWidget(self.btn_restart_all, 1, 2)
        actions.addWidget(self.btn_refresh, 2, 0, 1, 3)
        right.addLayout(actions)

        model_group = QtWidgets.QGroupBox("Transcriber Model Routing")
        model_layout = QtWidgets.QGridLayout(model_group)

        self.model_enable_default = QtWidgets.QCheckBox("Enable Default")
        self.model_default_combo = QtWidgets.QComboBox()
        self.model_enable_secondary = QtWidgets.QCheckBox("Enable Secondary")
        self.model_secondary_input = QtWidgets.QLineEdit()
        self.model_secondary_input.setPlaceholderText("comma-separated model keys")
        self.model_reload_btn = QtWidgets.QPushButton("Reload Models")
        self.model_save_btn = QtWidgets.QPushButton("Save Model Settings")

        self.model_reload_btn.clicked.connect(self._load_model_settings)
        self.model_save_btn.clicked.connect(self._save_model_settings)

        model_layout.addWidget(self.model_enable_default, 0, 0)
        model_layout.addWidget(self.model_default_combo, 0, 1)
        model_layout.addWidget(self.model_enable_secondary, 1, 0)
        model_layout.addWidget(self.model_secondary_input, 1, 1)
        model_layout.addWidget(self.model_reload_btn, 2, 0)
        model_layout.addWidget(self.model_save_btn, 2, 1)

        right.addWidget(model_group)

        top_split.addWidget(right_card)
        top_split.setStretchFactor(0, 3)
        top_split.setStretchFactor(1, 2)

        # Bottom: logs + status
        root.addWidget(QtWidgets.QLabel("Live Service Log"))
        self.log_box = QtWidgets.QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_box.setObjectName("systemLogBox")
        root.addWidget(self.log_box, 1)

        status_row = QtWidgets.QHBoxLayout()
        self.follow_logs = QtWidgets.QCheckBox("Follow Logs")
        self.follow_logs.setChecked(True)
        self.follow_logs.stateChanged.connect(self._on_follow_toggled)
        self.status_label = QtWidgets.QLabel("Ready")
        self.status_label.setStyleSheet("color:#b8c7d9;")
        status_row.addWidget(self.follow_logs)
        status_row.addWidget(self.status_label, 1)
        root.addLayout(status_row)

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.refresh_all)
        self._timer.start(1500)

        self.setStyleSheet(
            """
            QFrame#systemCard {
                border: 1px solid #1f3247;
                border-radius: 6px;
                background: #0c1823;
            }
            QPlainTextEdit#systemLogBox {
                border: 1px solid #2a4054;
                background: #08131d;
            }
            """
        )

        self._populate_services()
        self._load_model_settings()
        self.refresh_all()

    def _load_model_settings(self):
        models = _get_available_models()
        default_model, default_enabled, secondary_models, secondary_enabled = _read_env_settings()

        for m in [default_model, *secondary_models]:
            if m and m not in models:
                models.append(m)

        self.model_default_combo.clear()
        self.model_default_combo.addItems(models)
        if default_model:
            idx = self.model_default_combo.findText(default_model)
            if idx >= 0:
                self.model_default_combo.setCurrentIndex(idx)

        self.model_enable_default.setChecked(default_enabled)
        self.model_enable_secondary.setChecked(secondary_enabled)
        self.model_secondary_input.setText(",".join(secondary_models))

    def _save_model_settings(self):
        default_model = self.model_default_combo.currentText().strip()
        default_enabled = self.model_enable_default.isChecked()
        secondary_enabled = self.model_enable_secondary.isChecked()
        secondary_models_str = self.model_secondary_input.text().strip()

        ok = _update_transcriber_env(
            default_model,
            default_enabled,
            secondary_models_str,
            secondary_enabled,
        )
        if ok:
            self._set_status("Saved transcriber model settings.")
        else:
            self._set_status("Failed to save transcriber model settings.", error=True)

    def _populate_services(self):
        self.service_table.setRowCount(len(self._services))
        for row, svc in enumerate(self._services):
            item = QtWidgets.QTableWidgetItem(svc.label)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, svc.unit)
            self.service_table.setItem(row, 0, item)
            for col in range(1, 5):
                self.service_table.setItem(row, col, QtWidgets.QTableWidgetItem("..."))
        if self._services:
            self.service_table.selectRow(0)

    def _selected_unit_from_table(self) -> str:
        row = self.service_table.currentRow()
        if row < 0:
            return self._selected_unit
        item = self.service_table.item(row, 0)
        if item is None:
            return self._selected_unit
        unit = item.data(QtCore.Qt.ItemDataRole.UserRole)
        return str(unit) if unit else self._selected_unit

    def _on_service_selected(self):
        self._selected_unit = self._selected_unit_from_table()
        self.refresh_logs()

    def _on_follow_toggled(self, state: int):
        self._follow_logs = state == int(QtCore.Qt.CheckState.Checked)

    def _set_status(self, text: str, error: bool = False):
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color:#ff7b7b;" if error else "color:#b8c7d9;")

    def refresh_health(self):
        redis_ok = _redis_ping()
        mcp_ok = _tcp_check("127.0.0.1", 8000)
        ws_ok = _tcp_check("127.0.0.1", 8765)
        gpu = _gpu_mem()

        def mark(ok: bool) -> str:
            return "UP" if ok else "DOWN"

        lines = [
            "Core Services",
            f"Redis: {mark(redis_ok)}",
            f"MCP TCP 127.0.0.1:8000: {mark(mcp_ok)}",
            f"Websocket 127.0.0.1:8765: {mark(ws_ok)}",
            "",
            f"GPU Mem: {gpu}",
        ]
        self.health_box.setPlainText("\n".join(lines))

    def refresh_services(self):
        for row, svc in enumerate(self._services):
            info = _systemctl_show(svc.unit)
            active = info.get("ActiveState", "unknown")
            sub = info.get("SubState", "unknown")
            pid = info.get("ExecMainPID") or info.get("MainPID") or ""
            since = info.get("ExecMainStartTimestamp", "")

            active_item = QtWidgets.QTableWidgetItem(active)
            if active == "active":
                active_item.setForeground(QtGui.QColor("#59e39f"))
            elif active == "inactive":
                active_item.setForeground(QtGui.QColor("#ffc857"))
            else:
                active_item.setForeground(QtGui.QColor("#ff7b7b"))

            self.service_table.setItem(row, 1, active_item)
            self.service_table.setItem(row, 2, QtWidgets.QTableWidgetItem(sub))
            self.service_table.setItem(row, 3, QtWidgets.QTableWidgetItem(pid))
            self.service_table.setItem(row, 4, QtWidgets.QTableWidgetItem(since))

    def refresh_logs(self):
        unit = self._selected_unit_from_table()
        if not unit:
            return
        txt = _journal_tail(unit, 200)
        self.log_box.setPlainText(txt if txt.strip() else "(no logs)")
        self.log_box.verticalScrollBar().setValue(self.log_box.verticalScrollBar().maximum())

    def refresh_all(self):
        self.refresh_services()
        self.refresh_health()
        if self._follow_logs:
            self.refresh_logs()
        self._set_status(f"Selected: {self._selected_unit_from_table()} | follow_logs={'ON' if self._follow_logs else 'OFF'}")

    def _act_selected(self, verb: str):
        unit = self._selected_unit_from_table()
        ok, msg = _systemctl_action(unit, verb)
        self._set_status(msg, error=not ok)
        self.refresh_all()

    def _act_all(self, verb: str):
        messages: list[str] = []
        all_ok = True
        for svc in self._services:
            ok, msg = _systemctl_action(svc.unit, verb)
            all_ok = all_ok and ok
            messages.append(msg)
        self._set_status(" | ".join(messages), error=not all_ok)
        self.refresh_all()
