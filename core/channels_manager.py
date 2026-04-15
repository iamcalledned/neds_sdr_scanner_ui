"""
channels_manager.py
Handles storage, retrieval, and switching of channel presets.
"""

import logging
from typing import TYPE_CHECKING, Dict, Any

if TYPE_CHECKING:
    from .receiver import SDRReceiver
    from .config_manager import ConfigManager
    from .channel import Channel


log = logging.getLogger("ChannelsManager")


class ChannelsManager:
    """
    Manages channel presets and active channel instances per receiver.

    Presets are loaded from the main ConfigManager, not a local file.
    """

    def __init__(self, receiver: 'SDRReceiver', config_manager: 'ConfigManager', event_bus: Any):
        self.receiver = receiver
        self.config_manager = config_manager
        self.event_bus = event_bus
        self.presets: Dict[str, dict] = {}

        # Load presets immediately from the centralized config
        self.load_presets()

    def _emit_activity(self, message: str, level: str = "info"):
        self.event_bus.emit(
            "channel_activity",
            {
                "dongle": self.receiver.name,
                "level": level,
                "message": message,
            },
        )

    # -------------------------------------------------------------------------
    # Preset persistence (Now uses ConfigManager)
    # -------------------------------------------------------------------------
    def _get_dongle_config(self) -> Dict[str, Any] | None:
        """Helper to find this receiver's configuration block in the main config."""
        dongles_cfg = self.config_manager.config.get("dongles", [])
        for d_cfg in dongles_cfg:
            if d_cfg.get("name") == self.receiver.name:
                return d_cfg
        for d_cfg in dongles_cfg:
            if d_cfg.get("host") == self.receiver.host and int(d_cfg.get("port", -1)) == int(self.receiver.port):
                return d_cfg
        return None

    def load_presets(self):
        """Load channel presets for this specific dongle from the main config."""
        self.presets = {}
        d_cfg = self._get_dongle_config()
        if d_cfg and d_cfg.get("channels"):
            for ch_cfg in d_cfg["channels"]:
                # Use 'name' as the preset key
                self.presets[ch_cfg["name"]] = ch_cfg

        log.info("[%s] Loaded %d channel presets from config.yaml", self.receiver.name, len(self.presets))
        self._emit_activity(f"Loaded {len(self.presets)} channel preset(s) from config.yaml")


    def _save_presets_to_config(self):
        """Save current presets back to the main config file structure."""
        dongles_cfg = self.config_manager.config.get("dongles", [])
        
        # 1. Find the current dongle configuration block
        found_idx = -1
        for i, d_cfg in enumerate(dongles_cfg):
            if d_cfg.get("name") == self.receiver.name:
                found_idx = i
                break

        # 2. Rebuild the channels list from our current presets
        new_channels_list = list(self.presets.values())
        
        # 3. Update or create the dongle block
        if found_idx >= 0:
            dongles_cfg[found_idx]["channels"] = new_channels_list
        else:
            # Create a new, minimal config block if it wasn't found (unlikely for existing dongles)
            new_dongle_cfg = {
                "name": self.receiver.name,
                "host": self.receiver.host,
                "port": self.receiver.port,
                "gain": self.receiver.gain,
                "channels": new_channels_list,
            }
            dongles_cfg.append(new_dongle_cfg)
            
        self.config_manager.save()
        log.info("[%s] Saved %d channel presets to config.yaml", self.receiver.name, len(self.presets))
        self._emit_activity(
            f"Saved {len(self.presets)} channel preset(s) to {self.config_manager.path}"
        )
        self.event_bus.emit(
            "channel_presets_updated",
            {"dongle": self.receiver.name, "presets": self.list_presets()},
        )

    # -------------------------------------------------------------------------
    # Preset management
    # -------------------------------------------------------------------------
    def add_preset(self, name: str, frequency: float, squelch: float = -50,
                   tone_type: str | None = None, tone_value: float | None = None,
                   sink: str = "default"):
        """Add a new preset and save to config."""
        preset_data = {
            "name": name,
            "frequency": frequency,
            "squelch": squelch,
            "tone_type": tone_type,
            "tone_value": tone_value,
            "sink": sink
        }
        self.presets[name] = preset_data
        self._save_presets_to_config()
        log.info("[%s] Preset added: %s @ %.4f MHz", self.receiver.name, name, frequency / 1e6)
        self._emit_activity(f"Preset added: {name} @ {frequency / 1e6:.4f} MHz")

    def remove_preset(self, name: str):
        """Delete a preset by name and save to config."""
        if name in self.presets:
            del self.presets[name]
            self._save_presets_to_config()
            log.info("[%s] Preset removed: %s", self.receiver.name, name)
            self._emit_activity(f"Preset removed: {name}")

    def list_presets(self):
        """Return a list of preset names."""
        return list(self.presets.keys())

    async def set_channel(self, name: str):
        """
        Stop all active channels and start the one matching the preset name.
        Use add_channel_to_block() to add a channel alongside existing ones.
        """
        cfg = self.presets.get(name)
        if not cfg:
            log.warning("[%s] No such channel preset: %s", self.receiver.name, name)
            return

        freq = cfg.get("frequency")
        if freq is None:
            log.error("[%s] Preset %s has no frequency; cannot tune.", self.receiver.name, name)
            return

        # Stop existing channels
        for ch_id, ch in list(self.receiver.channels.items()):
            await ch.stop()
            del self.receiver.channels[ch_id]

        from .channel import Channel

        ch_id = cfg.get("name") or cfg.get("id") or name

        channel = Channel(
            id=ch_id,
            frequency=freq,
            squelch=cfg.get("squelch", -50.0),
            tone_type=cfg.get("tone_type"),
            tone_value=cfg.get("tone_value"),
            sink=cfg.get("sink", "default"),
            tune_offset_hz=cfg.get("tune_offset_hz"),
            receiver=self.receiver,
            event_bus=self.event_bus,
        )

        self.receiver.channels[ch_id] = channel
        channel.running = True

        # Tune hardware and set digital offset (single channel → offset = 0).
        await self.receiver._recompute_block_center()

        log.info(
            "[%s] Tuned to preset: %s @ %.4f MHz (squelch=%.1f, sink=%s)",
            self.receiver.name, ch_id, float(freq) / 1e6,
            float(cfg.get("squelch", -50.0)), cfg.get("sink", "default"),
        )
        self._emit_activity(
            f"Tuned to preset {ch_id} @ {float(freq) / 1e6:.4f} MHz "
            f"(squelch={float(cfg.get('squelch', -50.0)):.1f}, sink={cfg.get('sink', 'default')})"
        )
        self.event_bus.emit("channel_added", {"dongle": self.receiver.name, "channel": ch_id})

    async def add_channel_to_block(self, name: str):
        """
        Add a preset channel alongside any already-active channels on this dongle.
        The receiver automatically recomputes the hardware block centre and assigns
        each channel a digital frequency offset so it can be demodulated independently.
        """
        cfg = self.presets.get(name)
        if not cfg:
            log.warning("[%s] No such channel preset: %s", self.receiver.name, name)
            return

        freq = cfg.get("frequency")
        if freq is None:
            log.error("[%s] Preset %s has no frequency; cannot add.", self.receiver.name, name)
            return

        ch_id = cfg.get("name") or cfg.get("id") or name
        if ch_id in self.receiver.channels:
            log.info("[%s] Channel %s already active — pick a different preset to add to the block.",
                     self.receiver.name, ch_id)
            self._emit_activity(
                f"'{ch_id}' is already live — select a different preset and click + Add to Block"
            )
            return

        from .channel import Channel

        channel = Channel(
            id=ch_id,
            frequency=freq,
            squelch=cfg.get("squelch", -50.0),
            tone_type=cfg.get("tone_type"),
            tone_value=cfg.get("tone_value"),
            sink=cfg.get("sink", "default"),
            tune_offset_hz=cfg.get("tune_offset_hz"),
            receiver=self.receiver,
            event_bus=self.event_bus,
        )

        self.receiver.channels[ch_id] = channel
        channel.running = True

        # Retune block centre to cover all active channels.
        await self.receiver._recompute_block_center()

        log.info(
            "[%s] Added channel to block: %s @ %.4f MHz (offset %+.1f kHz)",
            self.receiver.name, ch_id, float(freq) / 1e6,
            channel.freq_offset_hz / 1e3,
        )
        self._emit_activity(
            f"Added {ch_id} @ {float(freq) / 1e6:.4f} MHz to block "
            f"(offset {channel.freq_offset_hz / 1e3:+.1f} kHz)"
        )
        self.event_bus.emit("channel_added", {"dongle": self.receiver.name, "channel": ch_id})