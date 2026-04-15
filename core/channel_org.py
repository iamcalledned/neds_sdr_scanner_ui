"""
channels_tab.py and channel.py merged - Top Halves
Provides the Channels UI tab for adding, editing, and tuning SDR channels.
"""

import asyncio
import logging # Added logging import
import time
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QLineEdit, QComboBox, QDoubleSpinBox,
    QSpinBox, QListWidget, QListWidgetItem, QMessageBox
)
from PyQt6.QtCore import Qt

try:
    from ..dsp.fm_demod import fm_demodulate
except ImportError:
    from dsp.fm_demod import fm_demodulate
from .squelch import SquelchGate
from .tone_detector import ToneDetector
from .audio_output import AudioOutput

log = logging.getLogger("Channel") # Defined logger


class Channel:
    def __init__(self, id, frequency, squelch=-50.0,
                 tone_type=None, tone_value=None, sink="default", tune_offset_hz=None,
                 freq_offset_hz=0.0, receiver=None, event_bus=None):
        self.id = id
        self.frequency = frequency
        self.receiver = receiver
        self.event_bus = event_bus
        self.squelch = SquelchGate(threshold_db=squelch)
        self.tone = ToneDetector(tone_type, tone_value)
        self.sink = sink
        self.tune_offset_hz = tune_offset_hz
        # Digital frequency offset from the hardware block center (Hz).
        # Set by the receiver's _recompute_block_center() when multiple channels share one dongle.
        self.freq_offset_hz = float(freq_offset_hz)
        self.audio = AudioOutput(sink)
        self.prev_phase = 0.0
        self.running = False
        self._last_gate_debug_ts = 0.0

    def _downsample_to_audio_rate(self, audio: "np.ndarray"):
        """Convert demod stream at RF rate down to output audio rate."""
        if audio.size == 0:
            return audio

        in_rate = int(getattr(self.receiver, "sample_rate", 2_400_000) or 2_400_000)
        out_rate = int(getattr(self.audio, "sample_rate", 48_000) or 48_000)

        if in_rate <= out_rate:
            return audio.astype("float32", copy=False)

        # Typical case: 2_400_000 -> 48_000 (factor 50)
        factor = max(1, int(round(in_rate / out_rate)))
        trimmed = (audio.size // factor) * factor
        if trimmed <= 0:
            return audio.astype("float32", copy=False)

        # Simple anti-aliasing average before decimation.
        block = audio[:trimmed].reshape(-1, factor)
        ds = block.mean(axis=1).astype("float32")

        # Remove DC bias after FM demod for cleaner audio/squelch behavior.
        ds -= ds.mean(dtype="float64")
        return ds

    async def start(self):
        """Tunes the dongle frequency and marks the channel as running."""
        """Marks the channel as running. The receiver is responsible for tuning."""
        log.info(
            "[%s] Attempting to tune to %.4f MHz (squelch=%.1f, sink=%s)",
            "[%s] Starting channel at %.4f MHz (squelch=%.1f, sink=%s)",
            self.id,
            self.frequency / 1e6,
            float(self.squelch.threshold_db),
            self.sink,
        )
        log.info(
            "[%s] DSP path: rf_sample_rate=%d -> audio_rate=%d",
            self.id,
            int(getattr(self.receiver, "sample_rate", 0) or 0),
            int(getattr(self.audio, "sample_rate", 0) or 0),
        )
        
        # Check if receiver is in valid state
        if not self.receiver or not self.receiver.client:
            log.error("[%s] ERROR: receiver or client is None!", self.id)
        if not self.receiver or not self.receiver.client or not self.receiver.client.connected:
            log.error("[%s] ERROR: Cannot start channel, receiver not connected.", self.id)
            return
        
        if not self.receiver.client.connected:
            log.error("[%s] ERROR: rtl_tcp client not connected!", self.id)
            return
        
        # tune the dongle to our frequency
        try:
            effective_hz = self.receiver.get_effective_tune_hz(self.frequency, self.tune_offset_hz)
            log.info(
                "[%s] Sending TUNE command request=%.4f MHz effective=%.4f MHz (offset=%+.0f Hz)",
                self.id,
                self.frequency / 1e6,
                effective_hz / 1e6,
                effective_hz - float(self.frequency),
            )
            await self.receiver.tune_frequency(self.frequency, self.tune_offset_hz)
            log.info("[%s] ✓ TUNE COMPLETE: request %.4f MHz (effective %.4f MHz)", self.id, self.frequency / 1e6, effective_hz / 1e6)
        except Exception as e:
            log.error("[%s] ✗ TUNE FAILED: %s", self.id, e, exc_info=True)
            return
        
        self.running = True
        log.info("[%s] Channel running, ready to process samples", self.id)

    async def stop(self):
        self.running = False
        self.audio.close()

    async def set_frequency(self, frequency):
        self.frequency = frequency
        await self.receiver.tune_frequency(frequency, self.tune_offset_hz)

    def set_sink(self, sink: str):
        self.sink = sink
        self.audio.set_output(sink)

    async def process_samples(self, iq):
        # Demodulate FM, decimate to audio rate, and get narrowband channel power —
        # all in one pass.  fm_demodulate LPFs to the centre channel before demod,
        # and returns the narrowband power so squelch works on the channel signal
        # rather than the full 2.4 MHz wideband noise floor.
        in_rate = int(getattr(self.receiver, "sample_rate", 2_400_000) or 2_400_000)
        out_rate = int(getattr(self.audio, "sample_rate", 48_000) or 48_000)
        audio, self.prev_phase, power_db = fm_demodulate(iq, self.prev_phase,
                                                          sample_rate=in_rate,
                                                          audio_rate=out_rate,
                                                          freq_offset_hz=self.freq_offset_hz)
        # Gate using narrowband channel power — responds correctly to the squelch dial.
        if not self.squelch.update_from_power(power_db):
            if getattr(self.receiver, "_scan_running", False):
                now = time.monotonic()
                if (now - self._last_gate_debug_ts) >= 1.0 and self.event_bus is not None:
                    self._last_gate_debug_ts = now
                    ptxt = f"{power_db:.1f}" if power_db is not None else "n/a"
                    self.event_bus.emit(
                        "channel_activity",
                        {
                            "dongle": getattr(self.receiver, "name", "unknown"),
                            "level": "debug",
                            "message": (
                                f"Scan gate closed on {self.id}: power={ptxt} dB, "
                                f"squelch={float(self.squelch.threshold_db):.1f} dB"
                            ),
                        },
                    )
            return
        # check tone squelch
        if not self.tone.match(audio):
            return
        if self.receiver is not None and hasattr(self.receiver, "notify_channel_activity"):
            self.receiver.notify_channel_activity(self.id, self.frequency, power_db)
        # play audio
        self.audio.write(audio)

class ChannelsTab(QWidget):
    """
    UI tab for channel preset management and live tuning.
    """

    def __init__(self, app_ctx, event_bus, parent=None):
        super().__init__(parent)
        self.app = app_ctx
        self.event_bus = event_bus

        self._setup_ui()
        self._connect_signals()

        self.current_dongle = None
        self.presets = {}

    # ------------------------------------------------------------------
    # UI layout
    # ------------------------------------------------------------------
    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # --- Receiver selection ---
        recv_layout = QHBoxLayout()
        recv_layout.addWidget(QLabel("Receiver:"))
        self.receiver_combo = QComboBox()
        recv_layout.addWidget(self.receiver_combo)
        layout.addLayout(recv_layout)

        # --- Preset list ---
        self.preset_list = QListWidget()
        layout.addWidget(QLabel("Channel Presets:"))
        layout.addWidget(self.preset_list)

        # --- Channel configuration form ---
        form_layout = QHBoxLayout()
        form_layout.addWidget(QLabel("Name:"))
        self.name_input = QLineEdit()
        form_layout.addWidget(self.name_input)

        form_layout.addWidget(QLabel("Freq (MHz):"))
        self.freq_input = QDoubleSpinBox()
        self.freq_input.setRange(0.01, 3000.0)
        self.freq_input.setDecimals(6)
        form_layout.addWidget(self.freq_input)

        form_layout.addWidget(QLabel("Gain (dB):"))
        self.gain_input = QSpinBox()
        self.gain_input.setRange(0, 60)
        form_layout.addWidget(self.gain_input)

        form_layout.addWidget(QLabel("Squelch (dB):"))
        self.squelch_input = QSpinBox()
        self.squelch_input.setRange(-120, 0)
        self.squelch_input.setValue(-50)
        form_layout.addWidget(self.squelch_input)

        layout.addLayout(form_layout)

        # --- Tone + Sink ---
        tone_layout = QHBoxLayout()
        tone_layout.addWidget(QLabel("Tone Type:"))
        self.tone_type_combo = QComboBox()
        self.tone_type_combo.addItems(["None", "PL", "DPL"])
        tone_layout.addWidget(self.tone_type_combo)

        tone_layout.addWidget(QLabel("Tone Value:"))
        self.tone_value_input = QDoubleSpinBox()
        self.tone_value_input.setRange(0.0, 300.0)
        self.tone_value_input.setDecimals(1)
        tone_layout.addWidget(self.tone_value_input)

        tone_layout.addWidget(QLabel("Sink:"))
        self.sink_input = QLineEdit("default")
        tone_layout.addWidget(self.sink_input)
        layout.addLayout(tone_layout)

        # --- Buttons ---
        btn_layout = QHBoxLayout()
        self.add_btn = QPushButton("Add Preset")
        self.remove_btn = QPushButton("Remove")
        self.tune_btn = QPushButton("Tune")
        btn_layout.addWidget(self.add_btn)
        btn_layout.addWidget(self.remove_btn)
        btn_layout.addWidget(self.tune_btn)
        layout.addLayout(btn_layout)

        layout.addStretch()
        self.setLayout(layout)

    # ------------------------------------------------------------------
    # Signals & events
    # ------------------------------------------------------------------
    def _connect_signals(self):
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.remove_btn.clicked.connect(self._on_remove_clicked)
        self.tune_btn.clicked.connect(self._on_tune_clicked)
        self.receiver_combo.currentIndexChanged.connect(self._on_receiver_changed)

        # Assuming the event bus has an 'on' method for subscription.
        # However, the core event bus uses 'subscribe'. I'll keep the original 'on' for compatibility with your UI files.
        self.event_bus.subscribe("channel_presets_updated", self._on_presets_updated)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------
    def _on_receiver_changed(self, idx):
        if idx < 0:
            return
        name = self.receiver_combo.currentText()
        self.current_dongle = name
        self._refresh_presets()

    def _on_presets_updated(self, data):
        dongle = data["dongle"]
        if dongle == self.current_dongle:
            self._refresh_presets()

    def _refresh_presets(self):
        self.preset_list.clear()
        if not self.current_dongle:
            return
        receiver = self.app.device_manager.receivers.get(self.current_dongle)
        if receiver:
            # NOTE: Getting channel list from the live SDRReceiver channels dict
            for ch_id, ch in getattr(receiver, "channels", {}).items():
                # Display only the live, active channels
                item = QListWidgetItem(f"{ch_id}  @ {ch.frequency/1e6:.4f} MHz (Active)")
                self.preset_list.addItem(item)
            
            # Display other non-active presets for tuning 
            # (If the UX supports showing both active and inactive presets)
            if hasattr(receiver, 'presets'):
                 active_ids = set(receiver.channels.keys())
                 for preset_name in receiver.presets.list_presets():
                    if preset_name not in active_ids:
                        # Display inactive presets differently
                        item = QListWidgetItem(f"{preset_name} (Ready)")
                        self.preset_list.addItem(item)


    async def _do_tune(self, name):
        receiver = self.app.device_manager.receivers.get(self.current_dongle)
        if not receiver:
            QMessageBox.warning(self, "No Receiver", "Please select a receiver first.")
            return
        # This calls the set_channel method on SDRReceiver, which uses ChannelsManager.set_channel
        await receiver.set_channel(name)
        self._refresh_presets() # Refresh UI immediately after tuning

    def _on_tune_clicked(self):
        item = self.preset_list.currentItem()
        if not item:
            return
        # Strip the "(Active)" or "(Ready)" parts before passing the name
        name = item.text().split('(')[0].strip()
        asyncio.create_task(self._do_tune(name))

    def _on_add_clicked(self):
        if not self.current_dongle:
            QMessageBox.warning(self, "No Receiver", "Select a receiver first.")
            return
        receiver = self.app.device_manager.receivers.get(self.current_dongle)
        if not receiver:
            return

        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "Missing Name", "Please enter a channel name.")
            return

        freq_mhz = self.freq_input.value()
        gain = self.gain_input.value()
        squelch = self.squelch_input.value()
        tone_type = self.tone_type_combo.currentText()
        tone_value = self.tone_value_input.value()
        sink = self.sink_input.text().strip() or "default"

        receiver.presets.add_preset(
            name=name,
            frequency=freq_mhz * 1e6,
            squelch=squelch,
            tone_type=None if tone_type == "None" else tone_type,
            tone_value=tone_value if tone_type != "None" else None,
            sink=sink
        )

        self._refresh_presets()

    def _on_remove_clicked(self):
        item = self.preset_list.currentItem()
        if not item:
            return
        # Only try to remove the name part
        name = item.text().split('(')[0].strip()
        receiver = self.app.device_manager.receivers.get(self.current_dongle)
        if receiver:
            receiver.presets.remove_preset(name)
            self._refresh_presets()

    # ------------------------------------------------------------------
    # API for parent window
    # ------------------------------------------------------------------
    def refresh_receivers(self):
        """Populate receiver list when devices connect."""
        self.receiver_combo.clear()
        for name in self.app.device_manager.receivers.keys():
            self.receiver_combo.addItem(name)
        if self.receiver_combo.count() > 0:
            self.receiver_combo.setCurrentIndex(0)
