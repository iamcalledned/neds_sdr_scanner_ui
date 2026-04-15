"""
overview_tab.py

Overview command-center tab for Ned's SDR Command Center.

This tab provides a high-level operational landing page that combines:
- top status cards
- radio summary
- service summary
- recent activity feed

It is intentionally read-focused and lightweight. Actions remain in the
specialized tabs for now, while this view gives the operator immediate
situational awareness.
"""

from __future__ import annotations

import subprocess
from collections import deque
from datetime import datetime
from typing import Any, Dict, List, Tuple

from PyQt6 import QtWidgets, QtCore


SERVICE_UNITS: List[Tuple[str, str]] = [
    ("scanner-mcp.service", "MCP"),
    ("scanner-recorder.service", "Recorder"),
    ("scanner-transcriber.service", "Transcriber"),
    ("scanner-websocket.service", "Websocket"),
    ("rtl_tcp@12000.service", "RTL 12000"),
    ("rtl_tcp@12001.service", "RTL 12001"),
    ("rtl_tcp@12002.service", "RTL 12002"),
    ("rtl_tcp@12003.service", "RTL 12003"),
    ("rtl_tcp@12004.service", "RTL 12004"),
]


class StatusCard(QtWidgets.QFrame):
    """Small summary card used across the Overview tab."""

    def __init__(self, title: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("overviewStatusCard")
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setMinimumHeight(90)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        self.title_label = QtWidgets.QLabel(title)
        self.title_label.setObjectName("overviewCardTitle")

        self.value_label = QtWidgets.QLabel("--")
        self.value_label.setObjectName("overviewCardValue")

        self.detail_label = QtWidgets.QLabel("")
        self.detail_label.setObjectName("overviewCardDetail")
        self.detail_label.setWordWrap(True)

        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.detail_label)
        layout.addStretch(1)

    def set_data(self, value: str, detail: str = "") -> None:
        self.value_label.setText(value)
        self.detail_label.setText(detail)


class OverviewTab(QtWidgets.QWidget):
    """High-level command-center landing page."""

    def __init__(self, ui_controller: Any, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = ui_controller
        self.activity_items: deque[str] = deque(maxlen=200)
        self.signal_levels: Dict[str, float] = {}

        self._build_ui()
        self._wire_events()
        self.refresh_all()

        self.refresh_timer = QtCore.QTimer(self)
        self.refresh_timer.setInterval(3000)
        self.refresh_timer.timeout.connect(self.refresh_all)
        self.refresh_timer.start()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        heading_row = QtWidgets.QHBoxLayout()
        self.heading = QtWidgets.QLabel("Command Center Overview")
        self.heading.setObjectName("overviewHeading")

        self.subheading = QtWidgets.QLabel(
            "Live summary of radios, services, and recent scanner activity"
        )
        self.subheading.setObjectName("overviewSubheading")

        heading_box = QtWidgets.QVBoxLayout()
        heading_box.setSpacing(2)
        heading_box.addWidget(self.heading)
        heading_box.addWidget(self.subheading)

        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_all)

        heading_row.addLayout(heading_box, 1)
        heading_row.addWidget(self.refresh_btn, 0)
        root.addLayout(heading_row)

        # Top cards
        cards_row = QtWidgets.QHBoxLayout()
        cards_row.setSpacing(12)

        self.card_radios = StatusCard("Connected Radios")
        self.card_channels = StatusCard("Active Channels")
        self.card_services = StatusCard("Critical Services")
        self.card_activity = StatusCard("Recent Activity")

        cards_row.addWidget(self.card_radios)
        cards_row.addWidget(self.card_channels)
        cards_row.addWidget(self.card_services)
        cards_row.addWidget(self.card_activity)
        root.addLayout(cards_row)

        # Main split area
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)

        top_panel = QtWidgets.QWidget()
        top_layout = QtWidgets.QHBoxLayout(top_panel)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(12)

        self.radios_group = QtWidgets.QGroupBox("Radio Summary")
        self.services_group = QtWidgets.QGroupBox("Service Summary")

        self.radios_table = QtWidgets.QTableWidget(0, 6)
        self.radios_table.setHorizontalHeaderLabels(
            ["Radio", "Host", "Port", "Status", "Channels", "Signal"]
        )
        self.radios_table.setAlternatingRowColors(True)
        self.radios_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.radios_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.radios_table.verticalHeader().setVisible(False)
        self.radios_table.horizontalHeader().setStretchLastSection(True)
        self.radios_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)

        radios_layout = QtWidgets.QVBoxLayout(self.radios_group)
        radios_layout.addWidget(self.radios_table)

        self.services_table = QtWidgets.QTableWidget(0, 4)
        self.services_table.setHorizontalHeaderLabels(
            ["Service", "State", "Substate", "PID"]
        )
        self.services_table.setAlternatingRowColors(True)
        self.services_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.services_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.services_table.verticalHeader().setVisible(False)
        self.services_table.horizontalHeader().setStretchLastSection(True)
        self.services_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)

        services_layout = QtWidgets.QVBoxLayout(self.services_group)
        services_layout.addWidget(self.services_table)

        top_layout.addWidget(self.radios_group, 3)
        top_layout.addWidget(self.services_group, 2)

        bottom_panel = QtWidgets.QWidget()
        bottom_layout = QtWidgets.QVBoxLayout(bottom_panel)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)

        activity_header = QtWidgets.QHBoxLayout()
        self.activity_label = QtWidgets.QLabel("Recent Activity")
        self.activity_label.setObjectName("overviewSectionTitle")
        self.clear_activity_btn = QtWidgets.QPushButton("Clear")
        self.clear_activity_btn.clicked.connect(self.clear_activity)
        activity_header.addWidget(self.activity_label)
        activity_header.addStretch(1)
        activity_header.addWidget(self.clear_activity_btn)

        self.activity_feed = QtWidgets.QPlainTextEdit()
        self.activity_feed.setReadOnly(True)
        self.activity_feed.setObjectName("overviewActivityFeed")

        bottom_layout.addLayout(activity_header)
        bottom_layout.addWidget(self.activity_feed)

        splitter.addWidget(top_panel)
        splitter.addWidget(bottom_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        root.addWidget(splitter, 1)

    # ------------------------------------------------------------------
    # Event wiring
    # ------------------------------------------------------------------
    def _wire_events(self) -> None:
        bus = getattr(self.ui, "event_bus", None)
        if bus is None:
            return

        bus.subscribe("receiver_created", self._on_refresh_event)
        bus.subscribe("receiver_connected", self._on_refresh_event)
        bus.subscribe("dongle_disconnected", self._on_refresh_event)
        bus.subscribe("channel_added", self._on_refresh_event)
        bus.subscribe("channel_removed", self._on_refresh_event)
        bus.subscribe("channel_presets_updated", self._on_refresh_event)
        bus.subscribe("channel_activity", self._on_channel_activity)
        bus.subscribe("signal_update", self._on_signal_update)
        bus.subscribe("signal_power", self._on_signal_update)

    def _on_refresh_event(self, _data: Dict[str, Any] | None = None) -> None:
        self.refresh_all()

    def _on_channel_activity(self, data: Dict[str, Any] | None = None) -> None:
        data = data or {}
        dongle = data.get("dongle", "system")
        level = str(data.get("level", "info")).upper()
        message = data.get("message", "(no message)")
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] [{level}] [{dongle}] {message}"
        self.activity_items.appendleft(line)
        self._render_activity_feed()
        self.refresh_cards_only()

    def _on_signal_update(self, data: Dict[str, Any] | None = None) -> None:
        data = data or {}
        dongle = data.get("dongle")
        power = data.get("power")
        if dongle is None or power is None:
            return
        try:
            self.signal_levels[str(dongle)] = float(power)
        except Exception:
            return
        self.refresh_radio_summary()

    # ------------------------------------------------------------------
    # Refresh helpers
    # ------------------------------------------------------------------
    def refresh_all(self) -> None:
        self.refresh_radio_summary()
        self.refresh_service_summary()
        self.refresh_cards_only()
        self._render_activity_feed()

    def refresh_cards_only(self) -> None:
        receivers = self._get_receivers()
        connected = sum(1 for _, r in receivers if getattr(getattr(r, "client", None), "connected", False))
        total_radios = len(receivers)
        total_channels = sum(len(getattr(r, "channels", {})) for _, r in receivers)

        healthy_services, total_services = self._service_health_counts()
        activity_count = len(self.activity_items)

        self.card_radios.set_data(
            f"{connected} / {total_radios}",
            "Connected receivers vs configured live receivers",
        )
        self.card_channels.set_data(
            str(total_channels),
            "Currently active logical channels across all radios",
        )
        self.card_services.set_data(
            f"{healthy_services} / {total_services}",
            "Critical services currently active",
        )
        self.card_activity.set_data(
            str(activity_count),
            "Recent activity items captured in this session",
        )

    def refresh_radio_summary(self) -> None:
        receivers = self._get_receivers()
        self.radios_table.setRowCount(len(receivers))

        for row, (name, receiver) in enumerate(receivers):
            host = str(getattr(receiver, "host", "127.0.0.1"))
            port = str(getattr(receiver, "port", ""))
            connected = bool(getattr(getattr(receiver, "client", None), "connected", False))
            status = "Connected" if connected else "Disconnected"
            channels = len(getattr(receiver, "channels", {}))
            signal_val = self.signal_levels.get(name)
            signal = f"{signal_val:.1f} dB" if signal_val is not None else "--"

            self._set_table_item(self.radios_table, row, 0, name)
            self._set_table_item(self.radios_table, row, 1, host)
            self._set_table_item(self.radios_table, row, 2, port)
            self._set_table_item(self.radios_table, row, 3, status, self._status_brush(connected))
            self._set_table_item(self.radios_table, row, 4, str(channels))
            self._set_table_item(self.radios_table, row, 5, signal)

        self.radios_table.resizeRowsToContents()

    def refresh_service_summary(self) -> None:
        services = self._collect_services()
        self.services_table.setRowCount(len(services))

        for row, svc in enumerate(services):
            label = svc["label"]
            active = svc["active"]
            sub = svc["sub"]
            pid = svc["pid"]
            color = self._status_brush(active == "active")

            self._set_table_item(self.services_table, row, 0, label)
            self._set_table_item(self.services_table, row, 1, active, color)
            self._set_table_item(self.services_table, row, 2, sub)
            self._set_table_item(self.services_table, row, 3, pid)

        self.services_table.resizeRowsToContents()

    def clear_activity(self) -> None:
        self.activity_items.clear()
        self._render_activity_feed()
        self.refresh_cards_only()

    def _render_activity_feed(self) -> None:
        if not self.activity_items:
            self.activity_feed.setPlainText("No activity yet.")
            return
        self.activity_feed.setPlainText("\n".join(self.activity_items))

    # ------------------------------------------------------------------
    # Data helpers
    # ------------------------------------------------------------------
    def _get_receivers(self) -> List[Tuple[str, Any]]:
        manager = getattr(self.ui, "device_manager", None)
        if manager is None:
            return []
        receivers = getattr(manager, "receivers", {}) or {}
        return sorted(receivers.items(), key=lambda item: item[0].lower())

    def _service_health_counts(self) -> Tuple[int, int]:
        services = self._collect_services()
        total = len(services)
        healthy = sum(1 for svc in services if svc["active"] == "active")
        return healthy, total

    def _collect_services(self) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        for unit, label in SERVICE_UNITS:
            info = self._systemctl_show(unit)
            out.append(
                {
                    "unit": unit,
                    "label": label,
                    "active": info.get("ActiveState", "unknown"),
                    "sub": info.get("SubState", "unknown"),
                    "pid": info.get("MainPID", "") or info.get("ExecMainPID", "") or "",
                }
            )
        return out

    def _systemctl_show(self, unit: str) -> Dict[str, str]:
        try:
            proc = subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "show",
                    unit,
                    "--property=ActiveState,SubState,MainPID,ExecMainPID",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=2,
            )
            data: Dict[str, str] = {}
            for line in proc.stdout.splitlines():
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                data[key.strip()] = value.strip()
            return data
        except Exception:
            return {
                "ActiveState": "unknown",
                "SubState": "unknown",
                "MainPID": "",
                "ExecMainPID": "",
            }

    # ------------------------------------------------------------------
    # UI helpers
    # ------------------------------------------------------------------
    def _set_table_item(
        self,
        table: QtWidgets.QTableWidget,
        row: int,
        col: int,
        text: str,
        foreground: QtCore.Qt.GlobalColor | None = None,
    ) -> None:
        item = QtWidgets.QTableWidgetItem(text)
        if foreground is not None:
            item.setForeground(foreground)
        table.setItem(row, col, item)

    def _status_brush(self, healthy: bool) -> QtCore.Qt.GlobalColor:
        return QtCore.Qt.GlobalColor.green if healthy else QtCore.Qt.GlobalColor.red
