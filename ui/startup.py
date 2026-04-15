"""
startup.py — SDR Device Discovery and TCP Setup (full UI)

This dialog shows:
- USB-detected SDR devices (device index + description)
- Local rtl_tcp servers discovered via TCP scan
- Buttons to Start TCP for a device or Connect to an existing TCP server

Notes:
- 'Start TCP' runs rtl_tcp as an async subprocess and updates status.
- 'Connect' creates an SDRReceiver placeholder via DeviceManager.attach_tcp and
  calls its connect() (async) so the receiver actually connects to the server.
"""

from PyQt6 import QtWidgets, QtGui, QtCore
import asyncio
import logging

log = logging.getLogger("StartupDialog")


class StartupDialog(QtWidgets.QDialog):
    def __init__(self, device_manager, parent=None):
        super().__init__(parent)
        self.device_manager = device_manager
        startup_cfg = self.device_manager.config_manager.config.setdefault("startup", {})
        self._selected_ports = set(startup_cfg.get("selected_ports", []))
        self.setWindowTitle("Neds SDR — SDR Device Setup")
        self.setMinimumSize(900, 420)

        layout = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QLabel("Detected RTL-SDR devices and user rtl_tcp services")
        header.setStyleSheet("font-size:16px; font-weight:bold; margin-bottom:6px;")
        layout.addWidget(header)

        # Split view: left = USB devices, right = TCP servers
        h = QtWidgets.QHBoxLayout()
        layout.addLayout(h)

        # Left: USB devices
        left_v = QtWidgets.QVBoxLayout()
        left_v.addWidget(QtWidgets.QLabel("USB Devices (hardware)"))
        self.usb_table = QtWidgets.QTableWidget(0, 4)
        self.usb_table.setHorizontalHeaderLabels(["Index", "Description", "Default Port", "Start TCP"])
        self.usb_table.horizontalHeader().setStretchLastSection(True)
        left_v.addWidget(self.usb_table)
        h.addLayout(left_v, 2)

        # Right: TCP servers
        right_v = QtWidgets.QVBoxLayout()
        right_v.addWidget(QtWidgets.QLabel("User rtl_tcp services (rtl_tcp@1200x)"))
        self.tcp_table = QtWidgets.QTableWidget(0, 7)
        self.tcp_table.setHorizontalHeaderLabels(["Use", "Service", "Port", "Device Index", "Service", "TCP", "Connect"])
        self.tcp_table.horizontalHeader().setStretchLastSection(True)
        right_v.addWidget(self.tcp_table)
        h.addLayout(right_v, 1)

        # Bottom controls
        controls = QtWidgets.QHBoxLayout()
        self.rescan_btn = QtWidgets.QPushButton("Rescan Devices")
        self.rescan_btn.clicked.connect(self.rescan)
        controls.addWidget(self.rescan_btn)

        self.tcp_scan_btn = QtWidgets.QPushButton("Refresh RTL Services")
        self.tcp_scan_btn.clicked.connect(self.refresh_services)
        controls.addWidget(self.tcp_scan_btn)

        self.connect_selected_btn = QtWidgets.QPushButton("Connect Selected")
        self.connect_selected_btn.clicked.connect(lambda: asyncio.create_task(self._connect_selected()))
        controls.addWidget(self.connect_selected_btn)

        self.continue_btn = QtWidgets.QPushButton("Continue to Control Panel")
        self.continue_btn.setEnabled(False)
        self.continue_btn.clicked.connect(self.accept)
        controls.addWidget(self.continue_btn)

        layout.addLayout(controls)

        # data structures mapping table rows
        self._usb_rows = {}   # device_index -> row
        self._tcp_rows = {}   # port -> row

        # initial population
        self.rescan()
        self.refresh_services()

        # periodic update: refresh status of started processes/connected receivers
        self._timer = QtCore.QTimer()
        self._timer.timeout.connect(self._refresh_statuses)
        self._timer.start(2000)

    # -----------------------
    # USB detection UI
    # -----------------------
    def rescan(self):
        devices = self.device_manager.detect_sdr_devices()
        self.usb_table.setRowCount(len(devices))
        self._usb_rows.clear()

        for row, dev in enumerate(devices):
            idx = dev["index"]
            desc = dev["description"]
            self.usb_table.setItem(row, 0, QtWidgets.QTableWidgetItem(str(idx)))
            self.usb_table.setItem(row, 1, QtWidgets.QTableWidgetItem(desc))

            port_edit = QtWidgets.QLineEdit(str(12000 + idx))
            port_edit.setMaximumWidth(100)
            self.usb_table.setCellWidget(row, 2, port_edit)

            start_btn = QtWidgets.QPushButton("Start TCP")
            start_btn.clicked.connect(
                lambda _, device_index=idx, pe=port_edit: asyncio.create_task(self._start_tcp(device_index, pe))
            )
            self.usb_table.setCellWidget(row, 3, start_btn)
            self._usb_rows[idx] = row

        # update continue button state (enabled if a receiver is connected)
        self._update_continue_state()

    # -----------------------
    # TCP scan UI
    # -----------------------
    def refresh_services(self):
        services = self.device_manager.discover_rtl_services()
        self._populate_tcp_table(services)

    def _populate_tcp_table(self, services):
        self.tcp_table.setRowCount(len(services))
        self._tcp_rows.clear()
        for row, service in enumerate(services):
            port = service["port"]
            use_box = QtWidgets.QCheckBox()
            use_box.setChecked(port in self._selected_ports)
            use_box.stateChanged.connect(lambda _, p=port, cb=use_box: self._set_service_selected(p, cb.isChecked()))
            self.tcp_table.setCellWidget(row, 0, use_box)

            self.tcp_table.setItem(row, 1, QtWidgets.QTableWidgetItem(service["service"]))
            self.tcp_table.setItem(row, 2, QtWidgets.QTableWidgetItem(str(port)))
            self.tcp_table.setItem(row, 3, QtWidgets.QTableWidgetItem(str(service["device_index"])))

            status = f"{service['active_state']}/{service['sub_state']}"
            item = QtWidgets.QTableWidgetItem(status)
            color = "green" if service["status"] == "running" else "orange"
            item.setForeground(QtGui.QColor(color))
            self.tcp_table.setItem(row, 4, item)

            tcp_item = QtWidgets.QTableWidgetItem("reachable" if service.get("tcp_reachable") else "down")
            tcp_item.setForeground(QtGui.QColor("green" if service.get("tcp_reachable") else "red"))
            self.tcp_table.setItem(row, 5, tcp_item)

            connect_btn = QtWidgets.QPushButton("Connect")
            connect_btn.clicked.connect(lambda _, p=port: asyncio.create_task(self._connect_to_tcp(p)))
            self.tcp_table.setCellWidget(row, 6, connect_btn)
            self._tcp_rows[port] = row

        self._update_continue_state()

    def _set_service_selected(self, port: int, selected: bool):
        if selected:
            self._selected_ports.add(port)
        else:
            self._selected_ports.discard(port)
        self._save_selected_ports()

    def _save_selected_ports(self):
        startup_cfg = self.device_manager.config_manager.config.setdefault("startup", {})
        startup_cfg["selected_ports"] = sorted(self._selected_ports)
        self.device_manager.config_manager.save()

    # -----------------------
    # Start rtl_tcp and update table
    # -----------------------
    async def _start_tcp(self, device_index: int, port_edit: QtWidgets.QLineEdit):
        port = int(port_edit.text())
        # set UI immediate feedback
        row = self._usb_rows.get(device_index)
        if row is not None:
            status_item = QtWidgets.QTableWidgetItem("Starting...")
            status_item.setForeground(QtGui.QColor("orange"))
            self.usb_table.setItem(row, 2, status_item)  # temporarily show status in port col

        try:
            proc = await self.device_manager.start_rtl_tcp(device_index, port)
            server_info = self.device_manager.tcp_servers.setdefault(port, {})
            server_info.update({"proc": proc, "device_index": device_index, "status": "running"})
            self.refresh_services()
            log.info("StartupDialog: rtl_tcp started for device %d on port %d", device_index, port)
        except Exception as e:
            log.error("StartupDialog: Failed to start rtl_tcp: %s", e)

    async def _connect_selected(self):
        log.info("StartupDialog._connect_selected: Connecting %d port(s): %s", len(self._selected_ports), sorted(self._selected_ports))
        for port in sorted(self._selected_ports):
            log.info("StartupDialog._connect_selected: Starting connection to port %d", port)
            await self._connect_to_tcp(port)
            log.info("StartupDialog._connect_selected: Completed connection to port %d", port)
        log.info("StartupDialog._connect_selected: All connections complete")

    # -----------------------
    # Connect to a running rtl_tcp server
    # -----------------------
    async def _connect_to_tcp(self, port: int):
        # attach a receiver object to existing tcp server and attempt to connect
        host = "127.0.0.1"
        log.info("StartupDialog._connect_to_tcp: [port %d] Starting connection sequence", port)
        
        server_info = self.device_manager.tcp_servers.get(port, {})
        if not server_info.get("tcp_reachable"):
            log.warning("StartupDialog._connect_to_tcp: [port %d] Server not reachable, attempting to start service", port)
            started = await self.device_manager.start_rtl_service(port)
            if not started:
                log.error("StartupDialog._connect_to_tcp: [port %d] service did not become reachable", port)
                row = self._tcp_rows.get(port)
                if row is not None:
                    item = QtWidgets.QTableWidgetItem("start failed")
                    item.setForeground(QtGui.QColor("red"))
                    self.tcp_table.setItem(row, 5, item)
                return

        # create receiver placeholder
        log.info("StartupDialog._connect_to_tcp: [port %d] Creating receiver via attach_tcp", port)
        recv = self.device_manager.attach_tcp(host, port)
        if not recv:
            log.error("StartupDialog._connect_to_tcp: [port %d] attach_tcp failed", port)
            return

        log.info("StartupDialog._connect_to_tcp: [port %d] Receiver created: %s (running=%s, connected=%s)", 
                 port, recv.name, getattr(recv, "running", False), getattr(recv.client, "connected", False))

        if getattr(recv, "running", False) and getattr(recv.client, "connected", False):
            log.info("StartupDialog._connect_to_tcp: [port %d] Already connected", port)
            self._update_continue_state()
            return

        # Connect async
        try:
            log.info("StartupDialog._connect_to_tcp: [port %d] Calling recv.connect()...", port)
            await recv.connect()
            log.info("StartupDialog._connect_to_tcp: [port %d] ✓ recv.connect() returned", port)
            
            # Check result
            if recv.running and recv.client.connected:
                log.info("StartupDialog._connect_to_tcp: [port %d] ✓ Receiver is RUNNING and CONNECTED", port)
                log.info("StartupDialog._connect_to_tcp: [port %d] Channels: %s", port, list(recv.channels.keys()))
                for ch_id, ch in recv.channels.items():
                    log.info("  Channel %s: freq=%.4f MHz, running=%s", ch_id, ch.frequency/1e6, ch.running)
            else:
                log.error("StartupDialog._connect_to_tcp: [port %d] ✗ Receiver NOT running or connected (running=%s, connected=%s)",
                         port, recv.running, recv.client.connected)
            
            # register in UI if connected
            # store receiver in device_manager.receivers
            # reflect connection in tcp table
            row = self._tcp_rows.get(port)
            if row is not None:
                status_item = QtWidgets.QTableWidgetItem("connected")
                status_item.setForeground(QtGui.QColor("green"))
                self.tcp_table.setItem(row, 5, status_item)
            self._update_continue_state()
            log.info("StartupDialog._connect_to_tcp: [port %d] Connection complete", port)
        except Exception as e:
            log.error("StartupDialog._connect_to_tcp: [port %d] Exception: %s", port, e, exc_info=True)
            row = self._tcp_rows.get(port)
            if row is not None:
                item = QtWidgets.QTableWidgetItem("Connect failed")
                item.setForeground(QtGui.QColor("red"))
                self.tcp_table.setItem(row, 5, item)

    # -----------------------
    # Periodic refresh of statuses
    # -----------------------
    def _refresh_statuses(self):
        self.refresh_services()
        self._update_continue_state()

    # -----------------------
    # Helpers
    # -----------------------
    def _update_continue_state(self):
        # enable continue if any receivers are connected (in device_manager.receivers list)
        any_connected = any(
            getattr(r, "running", False) and getattr(r, "client", None) and getattr(r.client, "connected", False)
            for r in self.device_manager.receivers.values()
        )
        self.continue_btn.setEnabled(any_connected)
