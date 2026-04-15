"""tcp_tab.py
Dongle management and live control interface for Neds SDR Control.
"""

from PyQt6 import QtWidgets, QtGui, QtCore
import asyncio


class TcpTab(QtWidgets.QWidget):
    """Displays all configured/discovered SDR dongles and connection controls."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.layout = QtWidgets.QVBoxLayout(self)

        title = QtWidgets.QLabel("SDR Dongles")
        title.setStyleSheet("font-size: 16px; font-weight: bold; margin-bottom: 8px;")
        self.layout.addWidget(title)

        hint = QtWidgets.QLabel("All known dongles are listed here. Connect will only succeed for reachable services.")
        hint.setStyleSheet("color:#9ab0c4;")
        self.layout.addWidget(hint)

        self.table = QtWidgets.QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Name", "Host", "Port", "Reachable", "Status", "Gain (dB)", "Connect", "Disconnect"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(6, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(7, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(5, 180)
        self.layout.addWidget(self.table)

        actions = QtWidgets.QHBoxLayout()
        refresh_btn = QtWidgets.QPushButton("Refresh Dongles")
        refresh_btn.clicked.connect(self.refresh_table)
        connect_selected_btn = QtWidgets.QPushButton("Connect Selected Ports")
        connect_selected_btn.clicked.connect(lambda: asyncio.create_task(self._connect_selected_ports()))
        self.auto_refresh_cb = QtWidgets.QCheckBox("Auto refresh")
        self.auto_refresh_cb.setChecked(False)
        self.auto_refresh_cb.stateChanged.connect(self._on_auto_refresh_changed)
        actions.addWidget(refresh_btn)
        actions.addWidget(connect_selected_btn)
        actions.addWidget(self.auto_refresh_cb)
        actions.addStretch()
        self.layout.addLayout(actions)

        self.refresh_table()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh_table)
        # Auto refresh is opt-in to avoid constant background discovery scans.

    def _all_rows(self):
        dm = self.app.device_manager
        services = dm.discover_rtl_services()
        cfg_dongles = dm.config_manager.config.get("dongles", [])

        by_port = {}

        for s in services:
            port = int(s.get("port", -1))
            by_port[port] = {
                "name": f"tcp_127_0_0_1_{port}",
                "host": "127.0.0.1",
                "port": port,
                "reachable": bool(s.get("tcp_reachable")),
                "service_status": s.get("status", "unknown"),
            }

        for d in cfg_dongles:
            try:
                port = int(d.get("port", -1))
            except Exception:
                continue
            if port not in by_port:
                by_port[port] = {
                    "name": d.get("name") or f"tcp_{str(d.get('host', '127_0_0_1')).replace('.', '_')}_{port}",
                    "host": d.get("host", "127.0.0.1"),
                    "port": port,
                    "reachable": False,
                    "service_status": "unknown",
                }
            else:
                by_port[port]["name"] = d.get("name") or by_port[port]["name"]

        rows = []
        for port in sorted(by_port.keys()):
            row = by_port[port]
            recv = None
            for name, r in dm.dongles.items():
                if int(getattr(r, "port", -1)) == port and getattr(r, "host", "") == row["host"]:
                    recv = r
                    row["name"] = name
                    break
            row["receiver"] = recv
            rows.append(row)
        return rows

    def refresh_table(self):
        rows = self._all_rows()
        self.table.setRowCount(len(rows))

        for i, row in enumerate(rows):
            recv = row.get("receiver")
            name = row.get("name", "-")
            host = row.get("host", "127.0.0.1")
            port = int(row.get("port", -1))
            reachable = bool(row.get("reachable"))
            running = bool(getattr(recv, "running", False)) if recv is not None else False

            self.table.setItem(i, 0, QtWidgets.QTableWidgetItem(str(name)))
            self.table.setItem(i, 1, QtWidgets.QTableWidgetItem(str(host)))
            self.table.setItem(i, 2, QtWidgets.QTableWidgetItem(str(port)))

            reach_item = QtWidgets.QTableWidgetItem("yes" if reachable else "no")
            reach_item.setForeground(QtGui.QColor("#59e39f" if reachable else "#ff7b7b"))
            self.table.setItem(i, 3, reach_item)

            status_text = "Connected" if running else ("Ready" if reachable else "Unavailable")
            status_item = QtWidgets.QTableWidgetItem(status_text)
            status_item.setForeground(QtGui.QColor("#59e39f" if running else ("#ffc857" if reachable else "#ff7b7b")))
            self.table.setItem(i, 4, status_item)

            gain = int(getattr(recv, "gain", 30)) if recv is not None else 30
            gain_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
            gain_slider.setRange(0, 50)
            gain_slider.setValue(gain)
            gain_slider.setEnabled(recv is not None)
            gain_slider.valueChanged.connect(
                lambda val, n=name: asyncio.create_task(self.set_gain(n, val))
            )
            self.table.setCellWidget(i, 5, gain_slider)

            connect_btn = QtWidgets.QPushButton("Connect")
            connect_btn.setEnabled((not running) and reachable)
            connect_btn.clicked.connect(
                lambda _, h=host, p=port, n=name: asyncio.create_task(self.connect_by_endpoint(h, p, n))
            )
            self.table.setCellWidget(i, 6, connect_btn)

            disconnect_btn = QtWidgets.QPushButton("Disconnect")
            disconnect_btn.setEnabled(running)
            disconnect_btn.clicked.connect(lambda _, n=name: asyncio.create_task(self.disconnect_dongle(n)))
            self.table.setCellWidget(i, 7, disconnect_btn)

            self.table.setRowHeight(i, 34)

    async def _connect_selected_ports(self):
        startup_cfg = self.app.device_manager.config_manager.config.setdefault("startup", {})
        selected = startup_cfg.get("selected_ports", [])
        for port in selected:
            await self.connect_by_endpoint("127.0.0.1", int(port), f"tcp_127_0_0_1_{int(port)}")
        self.refresh_table()

    async def set_gain(self, name: str, gain: int):
        await self.app.device_manager.set_gain(name, gain)

    async def connect_by_endpoint(self, host: str, port: int, name: str):
        dm = self.app.device_manager

        # if already attached, just connect
        recv = dm.dongles.get(name)
        if recv is None:
            recv = dm.attach_tcp(host, port, name=name, gain=30.0)
        if recv is None:
            self.app.log_tab.append_log(f"[UI] Could not attach receiver for {host}:{port}")
            self.refresh_table()
            return

        if not recv.client.connected:
            try:
                await recv.connect()
                self.app.log_tab.append_log(f"[UI] Connected {name} ({host}:{port})")
            except Exception as e:
                self.app.log_tab.append_log(f"[UI] Connection failed for {name}: {e}")

        self.refresh_table()

    async def disconnect_dongle(self, name: str):
        d = self.app.device_manager.dongles.get(name)
        if d and getattr(d, "running", False):
            port = int(getattr(d, "port", -1))
            await d.disconnect()
            self.app.log_tab.append_log(f"[UI] Disconnected dongle {name}")

            # Also stop rtl_tcp service so "stop" does not leave server process running.
            if port > 0:
                try:
                    proc = await asyncio.create_subprocess_exec(
                        "systemctl", "--user", "stop", f"rtl_tcp@{port}.service",
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    out, err = await proc.communicate()
                    if proc.returncode == 0:
                        self.app.log_tab.append_log(f"[UI] Stopped service rtl_tcp@{port}.service")
                    else:
                        msg = (err or out).decode(errors="ignore").strip()
                        self.app.log_tab.append_log(f"[UI] Service stop failed for rtl_tcp@{port}.service: {msg}")
                except Exception as e:
                    self.app.log_tab.append_log(f"[UI] Service stop exception for port {port}: {e}")

            self.refresh_table()

    def _on_auto_refresh_changed(self, state: int):
        enabled = state == int(QtCore.Qt.CheckState.Checked)
        if enabled:
            self.timer.start(3000)
        else:
            self.timer.stop()
