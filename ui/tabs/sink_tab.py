"""Direct output-device routing for scanner audio."""

import subprocess
import sounddevice as sd
from PyQt6 import QtWidgets, QtCore, QtGui

class SinkTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self._all_sinks: list[dict] = []

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(8)

        label = QtWidgets.QLabel("<b>Scanner Audio Outputs</b>")
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(label)

        help_text = QtWidgets.QLabel(
            "Select a playback device for live scanner audio. "
            "This routes audio directly and avoids PulseAudio loopback feedback."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)

        self.status_label = QtWidgets.QLabel("No output selected")
        self.status_label.setStyleSheet("color: #7fd6a9; font-weight: 600;")
        layout.addWidget(self.status_label)

        filter_row = QtWidgets.QHBoxLayout()
        self.show_all_cb = QtWidgets.QCheckBox("Show all outputs")
        self.show_all_cb.setChecked(False)
        self.show_all_cb.stateChanged.connect(self._render_sinks)
        filter_row.addWidget(self.show_all_cb)
        filter_row.addWidget(QtWidgets.QLabel("Filter:"))
        self.filter_input = QtWidgets.QLineEdit()
        self.filter_input.setPlaceholderText("type sink name...")
        self.filter_input.textChanged.connect(self._render_sinks)
        filter_row.addWidget(self.filter_input, 1)
        layout.addLayout(filter_row)

        default_button = QtWidgets.QPushButton("Use System Default Output")
        default_button.setMinimumHeight(32)
        default_button.clicked.connect(lambda: self.route_to_sink("default"))
        layout.addWidget(default_button)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Device", "Backend", "State", "Route"])
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setColumnWidth(0, 360)
        self.table.setColumnWidth(1, 120)
        self.table.setColumnWidth(2, 120)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        refresh_button = QtWidgets.QPushButton("Refresh Outputs")
        refresh_button.setMinimumHeight(30)
        refresh_button.clicked.connect(self.load_sinks)
        layout.addWidget(refresh_button)

        self.load_sinks()

    def _pulse_sinks(self):
        sinks = []
        try:
            result = subprocess.run(
                ["pactl", "list", "short", "sinks"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if result.returncode != 0:
                return sinks

            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) < 5:
                    continue
                sinks.append(
                    {
                        "name": parts[1],
                        "backend": parts[2],
                        "state": parts[-1],
                    }
                )
        except Exception:
            return sinks
        return sinks

    def _sounddevice_outputs(self):
        sinks = []
        try:
            for device in sd.query_devices():
                if device.get("max_output_channels", 0) <= 0:
                    continue
                sinks.append(
                    {
                        "name": device.get("name", "unknown"),
                        "backend": "sounddevice",
                        "state": f"{int(device.get('max_output_channels', 0))}ch @{int(device.get('default_samplerate', 0))}",
                    }
                )
        except Exception:
            pass
        return sinks

    def load_sinks(self):
        pulse_sinks = self._pulse_sinks()
        self._all_sinks = pulse_sinks if pulse_sinks else self._sounddevice_outputs()
        self._render_sinks()

    def _render_sinks(self):
        sinks = list(self._all_sinks)

        if not self.show_all_cb.isChecked():
            preferred = [s for s in sinks if str(s.get("name", "")).startswith("sdr_sink_")]
            if preferred:
                sinks = preferred

        needle = self.filter_input.text().strip().lower() if hasattr(self, "filter_input") else ""
        if needle:
            sinks = [s for s in sinks if needle in str(s.get("name", "")).lower()]

        if not sinks:
            self.table.setRowCount(1)
            msg = "No matching outputs" if self._all_sinks else "Could not enumerate outputs"
            self.table.setItem(0, 0, QtWidgets.QTableWidgetItem(msg))
            self.table.setItem(0, 1, QtWidgets.QTableWidgetItem("-"))
            self.table.setItem(0, 2, QtWidgets.QTableWidgetItem("-"))
            self.table.setCellWidget(0, 3, QtWidgets.QWidget())
            return

        sinks.sort(key=lambda s: (0 if str(s.get("name", "")).startswith("sdr_sink_") else 1, str(s.get("name", ""))))

        self.table.setRowCount(len(sinks))
        for row, sink in enumerate(sinks):
            sink_name = sink.get("name", f"output-{row}")
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(sink_name))
            self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(sink.get("backend", "-"))))

            state_text = str(sink.get("state", "-"))
            state_item = QtWidgets.QTableWidgetItem(state_text)
            st = state_text.upper()
            if "RUN" in st:
                state_item.setForeground(QtGui.QColor("#59e39f"))
            elif "IDLE" in st or "SUSPEND" in st:
                state_item.setForeground(QtGui.QColor("#ffc857"))
            else:
                state_item.setForeground(QtGui.QColor("#ff7b7b"))
            self.table.setItem(row, 2, state_item)

            button = QtWidgets.QPushButton("Use This Output")
            button.setMinimumHeight(28)
            if str(sink_name).startswith("sdr_sink_"):
                button.setStyleSheet("QPushButton { background: #1f5f45; border: 1px solid #2f8e67; }")
            button.clicked.connect(lambda _, sname=sink_name: self.route_to_sink(sname))
            self.table.setCellWidget(row, 3, button)
            self.table.setRowHeight(row, 34)

    def route_to_sink(self, sink_name):
        updated_channels = 0

        for receiver in self.app.device_manager.dongles.values():
            for channel in receiver.channels.values():
                channel.set_sink(sink_name)
                updated_channels += 1

        config = self.app.config_manager.config if self.app.config_manager else {}
        for dongle in config.get("dongles", []):
            for channel in dongle.get("channels", []):
                channel["sink"] = sink_name

        if self.app.config_manager:
            self.app.config_manager.save()

        target_name = "system default" if sink_name == "default" else sink_name
        self.status_label.setText(f"Routing active scanner audio to {target_name}")
        self.app.log_tab.append_log(
            f"[UI] Routed scanner audio to {target_name} for {updated_channels} active channel(s)"
        )
