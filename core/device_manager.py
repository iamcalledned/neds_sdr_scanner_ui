"""
device_manager.py

DeviceManager for runtime (live) SDR detection and TCP management.

Features:
- detect_sdr_devices(): discover attached RTL-SDR USB devices (pyrtlsdr preferred,
  fallback to rtl_test parsing).
- tcp_scan(): scan localhost ports for listening rtl_tcp servers.
- start_rtl_tcp(device_index, port): start rtl_tcp subprocess for a device index.
- attach_tcp(port, name): create and register an SDRReceiver attached to a running rtl_tcp.
- keeps simple internal maps:
    self.usb_devices -> list of {index, description}
    self.tcp_servers -> dict port -> {'proc':Proc or None, 'device_index':int|None, 'status':str}
    self.receivers -> dict name -> SDRReceiver (attached receivers)
"""

import asyncio
import logging
import socket
import shutil
import re
import os
import subprocess
from typing import List, Dict, Optional, Any

log = logging.getLogger("DeviceManager")

# Try to import pyrtlsdr for Python native detection (optional).
try:
    from rtlsdr import RtlSdr  # type: ignore
    _HAVE_PYRTLSDR = True
except Exception:
    _HAVE_PYRTLSDR = False

# Import receiver lazily to avoid circular imports
from .receiver import SDRReceiver  # noqa: E402


class DeviceManager:
    RTL_TCP_SERVICE_PORTS = list(range(12000, 12005))

    # NOTE: The DeviceManager now requires config_manager at initialization
    def __init__(self, config_manager, event_bus):
        self.config_manager = config_manager
        self.event_bus = event_bus
        self.usb_devices: List[Dict] = []
        self.tcp_servers: Dict[int, Dict] = {}
        self.receivers: Dict[str, SDRReceiver] = {}
        self.tcp_scan_ports = list(self.RTL_TCP_SERVICE_PORTS)
        self._started_procs: Dict[int, asyncio.subprocess.Process] = {}

    # -------------------------
    # USB Detection
    # -------------------------
    def detect_sdr_devices(self) -> List[Dict]:
        devices = []
        if _HAVE_PYRTLSDR:
            try:
                serials = RtlSdr.get_device_serial_addresses()
                for idx, serial in enumerate(serials):
                    desc = f"RTL-SDR (serial={serial})"
                    devices.append({"index": idx, "description": desc})
                log.info("DeviceManager: Found %d device(s) via pyrtlsdr.", len(devices))
                self.usb_devices = devices
                return devices
            except Exception as e:
                log.debug("DeviceManager: pyrtlsdr detection failed: %s", e)

        rtl_test_path = shutil.which("rtl_test")
        if not rtl_test_path:
            log.warning("DeviceManager: rtl_test not found on PATH and pyrtlsdr not available.")
            self.usb_devices = []
            return []

        try:
            proc = subprocess.run(
                [rtl_test_path, "-t"],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            out = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
            lines = out.splitlines()
            dev_lines = [l.strip() for l in lines if re.match(r"^\s*\d+:\s+", l)]
            for line in dev_lines:
                m = re.match(r"^(\d+):\s*(.+)$", line.strip())
                if m:
                    idx = int(m.group(1))
                    desc = m.group(2).strip()
                    devices.append({"index": idx, "description": desc})
            log.info("DeviceManager: Detected %d SDR device(s).", len(devices))
            self.usb_devices = devices
            return devices
        except Exception as e:
            log.error("DeviceManager: error while running rtl_test: %s", e)
            self.usb_devices = []
            return []

    # -------------------------
    # systemd user services
    # -------------------------
    def _service_name_for_port(self, port: int) -> str:
        return f"rtl_tcp@{port}.service"

    def _parse_systemctl_show_output(self, text: str) -> Dict[str, str]:
        data: Dict[str, str] = {}
        for line in text.splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip()
        return data

    def find_configured_dongle(self, host: str, port: int) -> Optional[Dict[str, Any]]:
        for dongle in self.config_manager.config.get("dongles", []):
            if dongle.get("host") == host and int(dongle.get("port", -1)) == int(port):
                return dongle
        return None

    def discover_rtl_services(self, ports: Optional[List[int]] = None) -> List[Dict[str, Any]]:
        if ports is None:
            ports = self.RTL_TCP_SERVICE_PORTS

        discovered: List[Dict[str, Any]] = []
        for port in ports:
            service_name = self._service_name_for_port(port)
            result = subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "show",
                    service_name,
                    "--property=Id,LoadState,ActiveState,SubState,UnitFileState",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            info = self._parse_systemctl_show_output(result.stdout)
            load_state = info.get("LoadState", "not-found")
            if load_state == "not-found":
                continue

            active_state = info.get("ActiveState", "inactive")
            sub_state = info.get("SubState", "dead")
            # Skip probing ports that already have an active receiver connection.
            # Standard rtl_tcp only allows one client; a probe would kick the receiver.
            active_ports = {
                r.port for r in self.receivers.values()
                if getattr(r, "client", None) and r.client.connected
            }
            if port in active_ports:
                tcp_reachable = True
                log.debug("DeviceManager: port %d has active receiver — skipping tcp_scan probe", port)
            else:
                tcp_reachable = port in self.tcp_scan([port], timeout=0.2)
            status = "running" if active_state == "active" and sub_state == "running" else active_state

            server_info = self.tcp_servers.setdefault(port, {})
            server_info.update(
                {
                    "proc": server_info.get("proc"),
                    "device_index": port - 12000,
                    "status": status,
                    "service": service_name,
                    "managed_by": "systemd",
                    "tcp_reachable": tcp_reachable,
                    "active_state": active_state,
                    "sub_state": sub_state,
                    "unit_file_state": info.get("UnitFileState", "unknown"),
                }
            )

            discovered.append(
                {
                    "service": service_name,
                    "port": port,
                    "device_index": port - 12000,
                    "active_state": active_state,
                    "sub_state": sub_state,
                    "unit_file_state": info.get("UnitFileState", "unknown"),
                    "status": status,
                    "tcp_reachable": tcp_reachable,
                }
            )

        log.info("DeviceManager: discovered %d rtl_tcp user service(s).", len(discovered))
        return discovered

    async def start_rtl_service(self, port: int) -> bool:
        service_name = self._service_name_for_port(port)
        proc = await asyncio.create_subprocess_exec(
            "systemctl",
            "--user",
            "start",
            service_name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            log.error(
                "DeviceManager: failed to start %s: %s",
                service_name,
                (stderr or stdout).decode(errors="ignore").strip(),
            )
            return False

        await asyncio.sleep(0.5)
        service_info = self.discover_rtl_services([port])
        return bool(service_info and service_info[0].get("tcp_reachable"))

    # -------------------------
    # TCP scanning
    # -------------------------
    def tcp_scan(self, ports: Optional[List[int]] = None, host: str = "127.0.0.1", timeout: float = 0.5) -> List[int]:
        if ports is None:
            ports = self.tcp_scan_ports
        open_ports = []
        for p in ports:
            is_open = False
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(timeout)
                    s.connect((host, p))
                    try:
                        banner = s.recv(128).decode(errors="ignore")
                        if "rtl" in banner.lower():
                            log.debug("DeviceManager: Found rtl_tcp banner on port %d", p)
                    except Exception:
                        pass
                    is_open = True
            except Exception:
                try:
                    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s6:
                        s6.settimeout(timeout)
                        s6.connect(("::1", p))
                        is_open = True
                except Exception:
                    pass
            if is_open:
                open_ports.append(p)
                server_info = self.tcp_servers.setdefault(p, {"proc": None, "device_index": None, "status": "found"})
                server_info["tcp_reachable"] = True
                server_info.setdefault("device_index", p - 12000 if p in self.RTL_TCP_SERVICE_PORTS else None)
            elif p in self.tcp_servers:
                self.tcp_servers[p]["tcp_reachable"] = False
        log.info("DeviceManager: tcp_scan found %d open rtl_tcp port(s): %s", len(open_ports), open_ports)
        return open_ports

    # -------------------------
    # Start rtl_tcp for a USB device
    # -------------------------
    async def start_rtl_tcp(self, device_index: int, port: int) -> Optional[asyncio.subprocess.Process]:
        service_info = self.discover_rtl_services([port])
        if service_info:
            started = await self.start_rtl_service(port)
            self.tcp_servers.setdefault(port, {})["status"] = "running" if started else "failed"
            return None

        rtl_tcp_path = shutil.which("rtl_tcp")
        if not rtl_tcp_path:
            log.error("DeviceManager: rtl_tcp binary not found on PATH.")
            return None

        try:
            dev_idx = int(device_index)
        except Exception:
            log.error("DeviceManager: invalid device index: %s", device_index)
            return None

        argv = [rtl_tcp_path, "-a", "127.0.0.1", "-p", str(port), "-d", str(dev_idx)]
        log.info("DeviceManager: launching rtl_tcp: %s", " ".join(argv))
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )

        self.tcp_servers[port] = {"proc": proc, "device_index": dev_idx, "status": "starting"}
        self._started_procs[dev_idx] = proc

        # Monitor rtl_tcp process lifetime so unexpected exits are logged.
        asyncio.create_task(self._watch_rtl_tcp_process(proc, dev_idx, port))

        await asyncio.sleep(0.5)
        if proc.returncode is not None:
            stdout, stderr = await proc.communicate()
            log.error("DeviceManager: rtl_tcp exited early. stdout=%s stderr=%s", stdout, stderr)
            self.tcp_servers[port]["status"] = "exited"
            return None

        self.tcp_servers[port]["status"] = "running"
        log.info("DeviceManager: rtl_tcp launched on port %d (device %d).", port, dev_idx)
        return proc

    async def _watch_rtl_tcp_process(self, proc: asyncio.subprocess.Process, dev_idx: int, port: int):
        """Log rtl_tcp exit details when the subprocess terminates."""
        returncode = await proc.wait()
        stdout = stderr = b""
        try:
            stdout, stderr = await proc.communicate()
        except Exception:
            pass

        if returncode == 0:
            log.info("DeviceManager: rtl_tcp process on port %d exited cleanly.", port)
        else:
            log.warning(
                "DeviceManager: rtl_tcp process on port %d exited with code %s. stdout=%s stderr=%s",
                port,
                returncode,
                stdout.decode(errors="ignore").strip(),
                stderr.decode(errors="ignore").strip(),
            )

        server_info = self.tcp_servers.get(port)
        if server_info is not None:
            server_info["status"] = "exited"
            server_info["proc"] = None

    # -------------------------
    # Attach to an existing rtl_tcp server (create receiver)
    # -------------------------
    def attach_tcp(
        self,
        host: str,
        port: int,
        name: Optional[str] = None,
        gain: float = 30.0,
    ) -> Optional[SDRReceiver]:
        """
        Attach a new SDRReceiver instance to a running rtl_tcp server.
        NOTE: Must pass config_manager to SDRReceiver.
        """
        hostname = host or "127.0.0.1"

        try:
            port = int(port)
        except Exception:
            log.error("DeviceManager.attach_tcp invalid port: %s", port)
            return None

        # default name if not provided
        configured = self.find_configured_dongle(hostname, port)
        if not name:
            name = (configured or {}).get("name") or f"tcp_{hostname.replace('.', '_')}_{port}"
        if configured and gain == 30.0:
            gain = float(configured.get("gain", gain))

        # prevent duplicate receiver names
        if name in self.receivers:
            log.warning("DeviceManager.attach_tcp: receiver name already exists: %s", name)
            return self.receivers[name]

        try:
            # Pass config_manager to SDRReceiver during creation
            receiver = SDRReceiver(
                name=name,
                host=hostname,
                port=port,
                gain=gain,
                event_bus=self.event_bus,
                config_manager=self.config_manager, # <--- CRITICAL: Pass the config manager
            )

            # register it
            self.receivers[name] = receiver
            self.tcp_servers.setdefault(
                port, {"proc": None, "device_index": None, "status": "found"}
            )

            log.info("DeviceManager: created receiver %s -> %s:%d", name, hostname, port)

            # Notify UI or backend listeners
            self.event_bus.emit(
                "receiver_created",
                {"name": name, "host": hostname, "port": port, "gain": gain},
            )

            return receiver

        except Exception as e:
            log.error("DeviceManager.attach_tcp failed: %s", e)
            return None

    # -------------------------
    # UI / Runtime Accessors
    # -------------------------
    @property
    def dongles(self) -> Dict[str, "SDRReceiver"]:
        """Return only active SDRReceiver objects (for live tabs)."""
        return dict(self.receivers)

    @property
    def usb_devices_info(self) -> List[Dict]:
        """Return raw USB hardware info separately for startup UI."""
        return list(self.usb_devices)


    # -------------------------
    # UI Helper Methods
    # -------------------------
    async def add_dongle(self, name: str, host: str, port: int, gain: float):
        """Add and attach new SDRReceiver by host:port."""
        if name in self.receivers:
            log.warning("DeviceManager.add_dongle: %s already exists", name)
            return self.receivers[name]
        recv = self.attach_tcp(host, port, name=name, gain=gain)
        if recv:
            await recv.connect()
            log.info("DeviceManager: Added dongle %s (%s:%d)", name, host, port)
        return recv

    async def set_gain(self, name: str, gain: float):
        """Set gain live for a receiver."""
        recv = self.receivers.get(name)
        if not recv:
            return
        recv.gain = gain
        try:
            await recv.client.set_gain(gain)
            log.info("[%s] gain -> %.1f dB", name, gain)
        except Exception as e:
            log.error("DeviceManager.set_gain error: %s", e)

    async def retune_channel(self, dongle: str, channel: str, freq_mhz: float):
        """Retune a channel by dongle/channel name."""
        recv = self.receivers.get(dongle)
        if not recv:
            log.error("No receiver %s for retune", dongle)
            return
        ch = recv.channels.get(channel)
        if not ch:
            log.error("No channel %s on %s", channel, dongle)
            return
        await ch.set_frequency(freq_mhz * 1e6)
        log.info("Retuned %s/%s → %.4f MHz", dongle, channel, freq_mhz)
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": dongle,
                "level": "info",
                "message": f"Retuned {dongle}/{channel} -> {freq_mhz:.4f} MHz",
            },
        )


    # -------------------------
    # Shutdown helpers
    # -------------------------
    async def shutdown(self):
        for rname, r in list(self.receivers.items()):
            try:
                await r.disconnect()
            except Exception:
                pass

        for dev_idx, proc in list(self._started_procs.items()):
            try:
                if proc.returncode is None:
                    proc.terminate()
                    await proc.wait()
                    log.info("DeviceManager: terminated rtl_tcp for device %d", dev_idx)
            except Exception:
                pass

        self._started_procs.clear()
        self.tcp_servers.clear()
        self.usb_devices.clear()
        self.receivers.clear()
        log.info("DeviceManager: shutdown complete.")