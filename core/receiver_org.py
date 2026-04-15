"""
receiver.py
High-level per-dongle SDR receiver runtime.

Each SDRReceiver instance manages one rtl_tcp connection and
multiple logical channels. Each channel can have its own
frequency, squelch, tone, and sink routing.
"""

import asyncio
import logging
import numpy as np
import time
from datetime import datetime, timezone
from pathlib import Path
from .rtl_tcp_client import RTL_TCP_Client
from .channels_manager import ChannelsManager
from typing import TYPE_CHECKING, Dict, Any

if TYPE_CHECKING:
    from .channel import Channel


log = logging.getLogger("SDRReceiver")


class SDRReceiver:
    """Manages a single rtl_tcp dongle and its associated channels."""

    def __init__(self, name: str, host: str, port: int, gain: float, event_bus: Any, config_manager: Any):
        # Configuration and Identity
        self.name = name
        self.host = host
        self.port = port
        self.gain = gain
        self.event_bus = event_bus
        self.config_manager = config_manager # Stored for use by channels_manager
        self.tune_offset_hz = self._load_tune_offset_hz()

        # Core Components
        self.client = RTL_TCP_Client(host, port)
        self.sample_rate = 2_400_000  # match SDR++ default shown in user's source config
        self.ppm_correction = 0
        self.direct_sampling = 0
        self.tuner_agc = False
        self.rtl_agc = False
        self.hw_offset_tuning = False
        self._load_source_settings()
        self.running = False
        self.channels: Dict[str, 'Channel'] = {} # Forward declaration of Channel type
        self._rx_task: asyncio.Task | None = None
        self._scan_task: asyncio.Task | None = None
        self._scan_running = False
        self._scan_dwell_s = 0.15
        self._scan_hold_s = 3.0
        self._scan_recent_activity_ts = 0.0
        self._scan_last_hit_ts = 0.0
        self._scan_active_freq_hz: float | None = None
        self._shutdown_requested = False

        # Per-dongle preset manager (Now receives config_manager)
        self.presets = ChannelsManager(self, self.config_manager, event_bus)

    def _find_dongle_cfg(self) -> Dict[str, Any] | None:
        dongles_cfg = self.config_manager.config.get("dongles", [])
        for d_cfg in dongles_cfg:
            if d_cfg.get("name") == self.name:
                return d_cfg
        for d_cfg in dongles_cfg:
            if d_cfg.get("host") == self.host and int(d_cfg.get("port", -1)) == int(self.port):
                return d_cfg
        return None

    def _load_tune_offset_hz(self) -> float:
        d_cfg = self._find_dongle_cfg()
        if not d_cfg:
            return 0.0
        try:
            return float(d_cfg.get("tune_offset_hz", 0.0) or 0.0)
        except Exception:
            log.warning("[%s] Invalid tune_offset_hz in config; using 0.0", self.name)
            return 0.0

    def _load_source_settings(self):
        d_cfg = self._find_dongle_cfg()
        if not d_cfg:
            return
        try:
            self.sample_rate = int(d_cfg.get("sample_rate", self.sample_rate) or self.sample_rate)
        except Exception:
            pass
        try:
            self.ppm_correction = int(d_cfg.get("ppm_correction", self.ppm_correction) or self.ppm_correction)
        except Exception:
            pass
        try:
            self.direct_sampling = int(d_cfg.get("direct_sampling", self.direct_sampling) or self.direct_sampling)
        except Exception:
            pass
        self.tuner_agc = bool(d_cfg.get("tuner_agc", self.tuner_agc))
        self.rtl_agc = bool(d_cfg.get("rtl_agc", self.rtl_agc))
        self.hw_offset_tuning = bool(d_cfg.get("hw_offset_tuning", self.hw_offset_tuning))

    def get_effective_tune_hz(self, requested_hz: float, channel_offset_hz: float | None = None) -> float:
        offset = self.tune_offset_hz if channel_offset_hz is None else float(channel_offset_hz)
        return float(requested_hz) + float(offset)

    async def tune_frequency(self, requested_hz: float, channel_offset_hz: float | None = None):
        effective_hz = self.get_effective_tune_hz(requested_hz, channel_offset_hz)
        offset = effective_hz - float(requested_hz)
        log.info(
            "[%s] Tune request %.6f MHz -> device %.6f MHz (offset=%+.0f Hz)",
            self.name,
            float(requested_hz) / 1e6,
            effective_hz / 1e6,
            offset,
        )
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "info",
                "message": (
                    f"set_frequency: Sending CMD 0x01 (SET_FREQ) with value {int(effective_hz)} "
                    f"({effective_hz / 1e6:.4f} MHz)"
                ),
            },
        )
        await self.client.set_frequency(effective_hz)
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "info",
                "message": "set_frequency: Command sent successfully",
            },
        )
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "info",
                "message": f"set_frequency: ✓ Frequency set to {effective_hz / 1e6:.4f} MHz",
            },
        )

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------

    async def connect(self):
        """Connect to TCP server, initialize base configuration, and start first channel."""
        self._shutdown_requested = False
        log.info("="*70)
        log.info("[%s] receiver.connect() STARTED", self.name)
        log.info("="*70)
        await self.client.connect()
        if not self.client.connected:
            log.error("[%s] Connection to rtl_tcp failed.", self.name)
            return
        await self._configure_source()

        # Mark running and start persistent reader loop
        self.running = True
        log.info("[%s] Connected to %s:%d (gain=%.1f)", self.name, self.host, self.port, self.gain)
        log.info(
            "[%s] Source settings: sample_rate=%d ppm=%d tuner_agc=%s rtl_agc=%s direct_sampling=%d hw_offset_tuning=%s tune_offset_hz=%+.0f",
            self.name,
            self.sample_rate,
            self.ppm_correction,
            self.tuner_agc,
            self.rtl_agc,
            self.direct_sampling,
            self.hw_offset_tuning,
            self.tune_offset_hz,
        )
        log.info("[%s] Active tune_offset_hz=%+.0f", self.name, self.tune_offset_hz)
        self._rx_task = asyncio.create_task(self._rx_loop())
        self.presets.load_presets()
        self.event_bus.emit("receiver_connected", {"name": self.name, "host": self.host, "port": self.port})
        self.event_bus.emit(
            "channel_presets_updated",
            {"dongle": self.name, "presets": self.presets.list_presets()},
        )

        if not self.channels and self.presets.list_presets():
            first_preset = self.presets.list_presets()[0]
            await self.set_channel(first_preset)
            log.info("[%s] Auto-loaded preset %s on connect.", self.name, first_preset)
        elif not self.channels:
            default_ch_id = "ch0"
            default_freq_hz = 145_500_000.0
            await self.add_channel(
                {
                    "id": default_ch_id,
                    "frequency": default_freq_hz,
                    "squelch": -90.0,
                    "tone_type": None,
                    "tone_value": None,
                    "sink": "default",
                }
            )
            log.warning(
                "[%s] No presets found; started fallback channel %s @ %.4f MHz.",
                self.name,
                default_ch_id,
                default_freq_hz / 1e6,
            )        
        # Final status
        log.info("[%s] ===== CONNECT COMPLETE =====", self.name)
        log.info("[%s] Receiver state: running=%s, connected=%s", self.name, self.running, self.client.connected)
        log.info("[%s] Active channels: %s", self.name, list(self.channels.keys()))
        for ch_id, ch in self.channels.items():
            log.info("  Channel %s: freq=%.4f MHz, running=%s, sink=%s", ch_id, ch.frequency/1e6, ch.running, ch.sink)

    async def disconnect(self):
        """Stop all channels and close TCP connection."""
        log.info("[%s] Shutting down receiver.", self.name)
        self._shutdown_requested = True
        self.running = False
        await self.stop_scan()

        # stop channels
        for ch in list(self.channels.values()):
            try:
                await ch.stop()
            except Exception:
                pass

        # close TCP client
        try:
            await self.client.close()
        except Exception:
            pass

        # cancel rx loop if still active
        if self._rx_task and not self._rx_task.done():
            self._rx_task.cancel()
            try:
                await self._rx_task
            except asyncio.CancelledError:
                pass

        self.event_bus.emit("dongle_disconnected", {"dongle": self.name})
        log.info("[%s] Receiver disconnected.", self.name)

    async def _configure_source(self):
        """Apply receiver source settings to rtl_tcp after connect/reconnect."""
        await self.client.set_gain_mode(not self.tuner_agc)
        await self.client.set_sample_rate(self.sample_rate)
        await asyncio.sleep(0.05)
        await self.client.set_ppm_correction(self.ppm_correction)
        await asyncio.sleep(0.05)
        await self.client.set_direct_sampling(self.direct_sampling)
        await asyncio.sleep(0.05)
        await self.client.set_rtl_agc(self.rtl_agc)
        await asyncio.sleep(0.05)
        await self.client.set_offset_tuning(self.hw_offset_tuning)
        await asyncio.sleep(0.05)
        await self.client.set_gain(self.gain)
        await asyncio.sleep(0.05)

    async def _attempt_reconnect(self) -> bool:
        """Try to reconnect rtl_tcp and restore active block tune state."""
        if self._shutdown_requested or not self.running:
            return False

        max_attempts = 5
        for attempt in range(1, max_attempts + 1):
            if self._shutdown_requested or not self.running:
                return False

            self.event_bus.emit(
                "channel_activity",
                {
                    "dongle": self.name,
                    "level": "warn",
                    "message": f"rtl_tcp disconnected; reconnect attempt {attempt}/{max_attempts}",
                },
            )

            try:
                await self.client.connect()
                if self.client.connected:
                    await self._configure_source()
                    if self.channels:
                        await self._recompute_block_center()
                    self.event_bus.emit(
                        "channel_activity",
                        {
                            "dongle": self.name,
                            "level": "info",
                            "message": "rtl_tcp reconnected; receiver resumed",
                        },
                    )
                    log.info("[%s] Reconnected to rtl_tcp after drop.", self.name)
                    return True
            except Exception as e:
                log.warning("[%s] Reconnect attempt %d failed: %s", self.name, attempt, e)

            await asyncio.sleep(min(5.0, float(attempt)))

        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "error",
                "message": "rtl_tcp reconnect failed after 5 attempts",
            },
        )
        return False

    # -------------------------------------------------------------------------
    # Channel Management
    # -------------------------------------------------------------------------

    async def _recompute_block_center(self):
        """
        Tune the hardware to the midpoint of all active channels and set each
        channel's digital freq_offset_hz so its signal lands at DC after the
        complex frequency shift in fm_demodulate.

        Single-channel case: hardware = channel frequency, offset = 0 (no change).
        Multi-channel case:  hardware = midpoint, each channel gets its own offset.

        Raises a warning (but does not error) if any channel falls outside the
        usable hardware bandwidth (sample_rate * 0.9 / 2 from centre).
        """
        if not self.channels:
            return

        freqs = [ch.frequency for ch in self.channels.values()]
        block_center = (min(freqs) + max(freqs)) / 2.0
        half_bw = self.sample_rate * 0.45  # 90 % of half-bandwidth for guard band

        for ch in self.channels.values():
            offset = ch.frequency - block_center
            if abs(offset) > half_bw:
                log.warning(
                    "[%s] Channel %s (%.4f MHz) is %.1f kHz from block centre — "
                    "outside usable bandwidth of %.0f kHz",
                    self.name, ch.id, ch.frequency / 1e6,
                    abs(offset) / 1e3, half_bw / 1e3,
                )
            ch.freq_offset_hz = offset

        # Tune hardware to block centre (applying dongle-level hardware offset).
        effective_hz = self.get_effective_tune_hz(block_center)
        await self.client.set_frequency(effective_hz)

        offsets_txt = ", ".join(
            f"{ch.id}: {ch.freq_offset_hz:+.0f} Hz" for ch in self.channels.values()
        )
        log.info(
            "[%s] Block centre %.6f MHz (hardware %.6f MHz) | %d ch | %s",
            self.name, block_center / 1e6, effective_hz / 1e6,
            len(self.channels), offsets_txt,
        )
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "info",
                "message": (
                    f"Block centre {block_center / 1e6:.6f} MHz | "
                    f"{len(self.channels)} channel(s) | {offsets_txt}"
                ),
            },
        )

    async def add_channel(self, channel_config: dict):
        """Create and start a new logical channel for this dongle."""
        from .channel import Channel  # ← move it here

        ch_id = channel_config.get("id", f"ch_{len(self.channels)}")
        if ch_id in self.channels:
            log.warning("[%s] Channel %s already exists.", self.name, ch_id)
            return

        # 1. Create the Channel instance, linking it to this receiver (self).
        channel = Channel(**channel_config, receiver=self, event_bus=self.event_bus)
        self.channels[ch_id] = channel

        # 2. Start the channel (connectivity check + initial single-channel tune).
        await channel.start()

        # 3. Retune hardware to block centre covering all active channels.
        #    This overrides the single-frequency tune done by channel.start() and
        #    assigns correct digital offsets to every channel in the block.
        await self._recompute_block_center()

        self.event_bus.emit("channel_added", {"dongle": self.name, "channel": ch_id})
        log.info("[%s] Added channel %s @ %.4f MHz", self.name, ch_id, channel.frequency / 1e6)

    async def remove_channel(self, ch_id: str):
        """Stop and remove a channel."""
        if ch_id not in self.channels:
            return
        await self.channels[ch_id].stop()
        del self.channels[ch_id]
        # Retune block centre now that there is one fewer channel.
        await self._recompute_block_center()
        self.event_bus.emit("channel_removed", {"dongle": self.name, "channel": ch_id})
        log.info("[%s] Removed channel %s", self.name, ch_id)

    async def set_channel(self, preset_name: str):
        """Replace all active channels with the named preset (single-channel mode)."""
        if not self.running:
            if self.client.connected:
                # Recover from stale running flag while transport is still up.
                log.warning("[%s] Receiver running flag was false while connected; recovering.", self.name)
                self.running = True
            else:
                log.warning("[%s] Receiver not running.", self.name)
                return
        await self.stop_scan()
        await self.presets.set_channel(preset_name)

    async def add_preset_to_block(self, preset_name: str):
        """Add a preset channel alongside any already-active channels (multi-channel mode)."""
        if not self.running:
            if self.client.connected:
                # Recover from stale running flag while transport is still up.
                log.warning("[%s] Receiver running flag was false while connected; recovering.", self.name)
                self.running = True
            else:
                log.warning("[%s] Receiver not running.", self.name)
                return
        await self.stop_scan()
        await self.presets.add_channel_to_block(preset_name)

    def notify_channel_activity(self, channel_id: str, frequency_hz: float, power_db: float | None = None):
        """Called by Channel when gated audio is passing; used by scan hold + hit logging."""
        now = time.monotonic()
        self._scan_recent_activity_ts = now
        self._scan_active_freq_hz = float(frequency_hz)

        # Log/emit at most once per hold window to avoid flooding.
        if (now - self._scan_last_hit_ts) < max(0.5, self._scan_hold_s):
            return

        self._scan_last_hit_ts = now
        mhz = float(frequency_hz) / 1e6
        ptxt = f", power={power_db:.1f} dB" if power_db is not None else ""
        msg = f"Station hit: {channel_id} @ {mhz:.6f} MHz{ptxt}"
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "info",
                "message": msg,
            },
        )
        self._append_station_hit(channel_id, frequency_hz, power_db)

    def _append_station_hit(self, channel_id: str, frequency_hz: float, power_db: float | None):
        """Append scanner hit lines to a simple persistent log file."""
        try:
            base = Path(self.config_manager.path).resolve().parent.parent
            log_dir = base / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            out = log_dir / "stations_found.log"
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            ptxt = f"{power_db:.1f}" if power_db is not None else ""
            line = f"{ts},dongle={self.name},channel={channel_id},freq_mhz={float(frequency_hz)/1e6:.6f},power_db={ptxt}\n"
            with out.open("a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            log.debug("[%s] station log write failed: %s", self.name, e)

    def _scan_channel(self):
        if not self.channels:
            return None
        return next(iter(self.channels.values()))

    async def start_scan_range(
        self,
        center_mhz: float,
        span_khz: float,
        step_khz: float,
        dwell_ms: int = 150,
        hold_ms: int = 3000,
    ):
        """Start frequency sweep around a center frequency for this receiver."""
        await self.stop_scan()

        if not self.running or not self.client.connected:
            raise RuntimeError("Receiver is not connected")

        step_hz = max(1.0, float(step_khz) * 1_000.0)
        span_hz = max(0.0, float(span_khz) * 1_000.0)
        center_hz = float(center_mhz) * 1_000_000.0

        start_hz = center_hz - (span_hz / 2.0)
        end_hz = center_hz + (span_hz / 2.0)

        freqs: list[float] = []
        f = start_hz
        while f <= end_hz + 0.5:
            freqs.append(round(f))
            f += step_hz

        if not freqs:
            freqs = [round(center_hz)]

        self._scan_dwell_s = max(0.03, int(dwell_ms) / 1000.0)
        self._scan_hold_s = max(0.2, int(hold_ms) / 1000.0)
        self._scan_recent_activity_ts = 0.0
        self._scan_last_hit_ts = 0.0
        self._scan_running = True

        offset_note = ""
        if abs(self.tune_offset_hz) >= 1.0:
            offset_note = (
                f" !! tune_offset_hz={self.tune_offset_hz:+.0f} Hz is BYPASSED in scan mode "
                f"(hardware will tune to exact target frequencies)"
            )

        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.name,
                "level": "info",
                "message": (
                    f"Scan started around {center_mhz:.6f} MHz "
                    f"(span={span_khz:.1f} kHz, step={step_khz:.3f} kHz, "
                    f"points={len(freqs)}, dwell={dwell_ms}ms, hold={hold_ms}ms)"
                    f"{offset_note}"
                ),
            },
        )
        self._scan_task = asyncio.create_task(self._scan_loop(freqs), name=f"scan_{self.name}")

    async def stop_scan(self):
        self._scan_running = False
        if self._scan_task and not self._scan_task.done():
            self._scan_task.cancel()
            try:
                await self._scan_task
            except asyncio.CancelledError:
                pass
        self._scan_task = None

    async def _scan_loop(self, freqs_hz: list[float]):
        """
        Scan loop: commands the hardware DIRECTLY to target frequencies.
        The per-dongle tune_offset_hz is intentionally bypassed here because
        scan steps are the frequencies you want to RECEIVE, not pre-compensated
        values. Offset only makes sense for fixed preset channels.
        """
        idx = 0
        try:
            while self._scan_running and self.running and self.client.connected:
                ch = self._scan_channel()
                if ch is None:
                    await asyncio.sleep(0.1)
                    continue

                freq_hz = float(freqs_hz[idx % len(freqs_hz)])
                idx += 1

                # Bypass offset: send the exact target frequency to the hardware.
                ch.frequency = freq_hz
                await self.client.set_frequency(freq_hz)
                self.event_bus.emit(
                    "channel_activity",
                    {
                        "dongle": self.name,
                        "level": "debug",
                        "message": f"Scan -> {freq_hz / 1e6:.6f} MHz (no offset)",
                    },
                )

                await asyncio.sleep(self._scan_dwell_s)

                # If activity happened recently, hold on current hit frequency.
                if (time.monotonic() - self._scan_recent_activity_ts) <= (self._scan_dwell_s + 0.1):
                    hold_until = time.monotonic() + self._scan_hold_s
                    self.event_bus.emit(
                        "channel_activity",
                        {
                            "dongle": self.name,
                            "level": "info",
                            "message": f"Scan hold on {freq_hz / 1e6:.6f} MHz for {self._scan_hold_s:.1f}s",
                        },
                    )
                    while self._scan_running and self.running and self.client.connected and time.monotonic() < hold_until:
                        await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.error("[%s] scan loop error: %s", self.name, e)
            self.event_bus.emit(
                "channel_activity",
                {
                    "dongle": self.name,
                    "level": "error",
                    "message": f"Scan loop error: {e}",
                },
            )
        finally:
            self._scan_running = False
            self._scan_task = None
            self.event_bus.emit(
                "channel_activity",
                {
                    "dongle": self.name,
                    "level": "info",
                    "message": "Scan stopped",
                },
            )

    # -------------------------------------------------------------------------
    # Persistent RX Loop
    # -------------------------------------------------------------------------
    async def _rx_loop(self):
        log.info("[%s] Receiver loop started.", self.name)
        buffer_size = 16384
        try:
            while self.running:
                if not self.client.connected:
                    reconnected = await self._attempt_reconnect()
                    if not reconnected:
                        if self._shutdown_requested:
                            break
                        await asyncio.sleep(0.2)
                        continue

                iq_bytes = await self.client.read_iq(buffer_size)
                if not iq_bytes:
                    if not self.client.connected:
                        continue
                    await asyncio.sleep(0.05)
                    continue
                iq = np.frombuffer(iq_bytes, dtype=np.uint8).astype(np.float32)
                iq = (iq - 127.5) / 127.5

                # Emit signal power
                power_db = 10 * np.log10(np.mean(iq ** 2) + 1e-12)
                self.event_bus.emit("signal_update", {"dongle": self.name, "power": power_db})

                # Feed samples to channels
                for ch in list(self.channels.values()):
                    try:
                        await ch.process_samples(iq)
                    except Exception as e:
                        log.error("[%s] Channel %s processing error: %s", self.name, ch.id, e)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.error("[%s] Receiver loop error: %s", self.name, e)
        finally:
            self.running = False
            await self.client.close()
            log.info("[%s] Receiver loop exited.", self.name)