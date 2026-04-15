"""
sdr_tab.py
Clean tuner control room — one dongle at a time, multi-channel, rename-friendly.
"""

from __future__ import annotations
import asyncio
import subprocess
from collections import deque

from PyQt6 import QtWidgets, QtCore, QtGui
from PyQt6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QDial,
    QPlainTextEdit, QFrame, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView,
)
from PyQt6.QtCore import Qt

try:
    import sounddevice as sd
except Exception:
    sd = None


class SdrTab(QtWidgets.QWidget):
    """Clean tuner control room — per-dongle channel management."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self._activity_items = deque(maxlen=400)
        self._sink_options: list[str] = []

        self._build_ui()
        self._sink_options = self._discover_sink_options()
        self.refresh_table()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(6)

        # ═══════════════════════════════════════════════════════════════
        # TOP — Dongle selector · Gain · Overall signal
        # ═══════════════════════════════════════════════════════════════
        dongle_frame = QFrame()
        dongle_frame.setFrameShape(QFrame.Shape.StyledPanel)
        dongle_layout = QHBoxLayout(dongle_frame)
        dongle_layout.setContentsMargins(8, 6, 8, 6)

        dongle_layout.addWidget(QLabel("Dongle:"))
        self.dongle_combo = QComboBox()
        self.dongle_combo.setMinimumWidth(200)
        self.dongle_combo.currentIndexChanged.connect(self._on_dongle_changed)
        dongle_layout.addWidget(self.dongle_combo)

        dongle_layout.addWidget(QLabel("Name:"))
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("friendly name…")
        self.label_edit.setMaximumWidth(180)
        dongle_layout.addWidget(self.label_edit)

        self.rename_btn = QPushButton("Rename")
        self.rename_btn.setMaximumWidth(80)
        self.rename_btn.clicked.connect(self._rename_dongle)
        dongle_layout.addWidget(self.rename_btn)

        dongle_layout.addSpacing(16)
        dongle_layout.addWidget(QLabel("Gain:"))
        self.gain_slider = QDial()
        self.gain_slider.setNotchesVisible(True)
        self.gain_slider.setWrapping(False)
        self.gain_slider.setRange(0, 60)
        self.gain_slider.setFixedSize(52, 52)
        self.gain_slider.sliderReleased.connect(self._on_gain_released)
        self.gain_slider.valueChanged.connect(lambda v: self.gain_label.setText(f"{v} dB"))
        dongle_layout.addWidget(self.gain_slider)

        self.gain_label = QLabel("0 dB")
        self.gain_label.setMinimumWidth(48)
        dongle_layout.addWidget(self.gain_label)

        dongle_layout.addSpacing(16)
        self.signal_label = QLabel("Signal: —")
        self.signal_label.setStyleSheet(
            "padding:2px 10px; border:1px solid #29445b; border-radius:10px; background:#0d2231;"
        )
        dongle_layout.addWidget(self.signal_label)

        dongle_layout.addStretch()
        root.addWidget(dongle_frame)

        # ═══════════════════════════════════════════════════════════════
        # MIDDLE — Tune controls
        # ═══════════════════════════════════════════════════════════════

        # ── Row 1: preset + direct tune + save ───────────────────────
        action_frame = QFrame()
        action_frame.setFrameShape(QFrame.Shape.StyledPanel)
        action_layout = QHBoxLayout(action_frame)
        action_layout.setContentsMargins(8, 5, 8, 5)

        action_layout.addWidget(QLabel("Preset:"))
        self.channel_combo = QComboBox()
        self.channel_combo.setMinimumWidth(160)
        action_layout.addWidget(self.channel_combo)

        self.tune_btn = QPushButton("Tune")
        self.tune_btn.clicked.connect(lambda: asyncio.create_task(self.tune_selected_channel()))
        action_layout.addWidget(self.tune_btn)

        self.add_to_block_btn = QPushButton("+ Add to Block")
        self.add_to_block_btn.setToolTip(
            "Add preset alongside currently active channels.\n"
            "The hardware re-centres automatically to cover all frequencies."
        )
        self.add_to_block_btn.clicked.connect(lambda: asyncio.create_task(self.add_channel_to_block()))
        action_layout.addWidget(self.add_to_block_btn)

        action_layout.addSpacing(12)
        action_layout.addWidget(QLabel("Direct MHz:"))
        self.direct_freq_input = QDoubleSpinBox()
        self.direct_freq_input.setRange(0.01, 3000.0)
        self.direct_freq_input.setDecimals(6)
        self.direct_freq_input.setSingleStep(0.0125)
        self.direct_freq_input.setValue(145.5)
        self.direct_freq_input.setMaximumWidth(140)
        action_layout.addWidget(self.direct_freq_input)

        self.direct_tune_btn = QPushButton("Tune MHz")
        self.direct_tune_btn.clicked.connect(lambda: asyncio.create_task(self.tune_direct_frequency()))
        action_layout.addWidget(self.direct_tune_btn)

        action_layout.addSpacing(12)
        action_layout.addWidget(QLabel("Save As:"))
        self.save_name_input = QLineEdit()
        self.save_name_input.setPlaceholderText("preset name")
        self.save_name_input.setMaximumWidth(150)
        action_layout.addWidget(self.save_name_input)

        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self.save_current_channel)
        action_layout.addWidget(self.save_btn)

        action_layout.addStretch()
        root.addWidget(action_frame)

        # ── Row 2: scan ───────────────────────────────────────────────
        scan_frame = QFrame()
        scan_frame.setFrameShape(QFrame.Shape.StyledPanel)
        scan_layout = QHBoxLayout(scan_frame)
        scan_layout.setContentsMargins(8, 5, 8, 5)

        scan_layout.addWidget(QLabel("Center (MHz):"))
        self.scan_center_input = QDoubleSpinBox()
        self.scan_center_input.setRange(0.01, 3000.0)
        self.scan_center_input.setDecimals(6)
        self.scan_center_input.setSingleStep(0.0125)
        self.scan_center_input.setValue(162.4755)
        self.scan_center_input.setMaximumWidth(130)
        scan_layout.addWidget(self.scan_center_input)

        scan_layout.addWidget(QLabel("Span (kHz):"))
        self.scan_span_input = QDoubleSpinBox()
        self.scan_span_input.setRange(0.0, 20000.0)
        self.scan_span_input.setDecimals(1)
        self.scan_span_input.setSingleStep(12.5)
        self.scan_span_input.setValue(250.0)
        self.scan_span_input.setMaximumWidth(100)
        scan_layout.addWidget(self.scan_span_input)

        scan_layout.addWidget(QLabel("Step (kHz):"))
        self.scan_step_input = QDoubleSpinBox()
        self.scan_step_input.setRange(1.0, 200.0)
        self.scan_step_input.setDecimals(3)
        self.scan_step_input.setSingleStep(0.5)
        self.scan_step_input.setValue(12.5)
        self.scan_step_input.setMaximumWidth(90)
        scan_layout.addWidget(self.scan_step_input)

        scan_layout.addWidget(QLabel("Dwell (ms):"))
        self.scan_dwell_input = QSpinBox()
        self.scan_dwell_input.setRange(30, 3000)
        self.scan_dwell_input.setValue(150)
        self.scan_dwell_input.setMaximumWidth(80)
        scan_layout.addWidget(self.scan_dwell_input)

        scan_layout.addWidget(QLabel("Hold (ms):"))
        self.scan_hold_input = QSpinBox()
        self.scan_hold_input.setRange(200, 20000)
        self.scan_hold_input.setValue(3500)
        self.scan_hold_input.setMaximumWidth(80)
        scan_layout.addWidget(self.scan_hold_input)

        self.scan_start_btn = QPushButton("Start Scan")
        self.scan_start_btn.clicked.connect(lambda: asyncio.create_task(self.start_scan_around()))
        scan_layout.addWidget(self.scan_start_btn)

        self.scan_stop_btn = QPushButton("Stop")
        self.scan_stop_btn.clicked.connect(lambda: asyncio.create_task(self.stop_scan()))
        scan_layout.addWidget(self.scan_stop_btn)

        self.scan_noaa_btn = QPushButton("NOAA 162.4755")
        self.scan_noaa_btn.clicked.connect(self.apply_noaa_preset)
        scan_layout.addWidget(self.scan_noaa_btn)

        scan_layout.addSpacing(12)
        scan_layout.addWidget(QLabel("Offset (Hz):"))
        self.tune_offset_input = QSpinBox()
        self.tune_offset_input.setRange(-10_000_000, 10_000_000)
        self.tune_offset_input.setSingleStep(250)
        self.tune_offset_input.setValue(0)
        self.tune_offset_input.setMaximumWidth(110)
        scan_layout.addWidget(self.tune_offset_input)

        self.apply_offset_btn = QPushButton("Apply")
        self.apply_offset_btn.clicked.connect(lambda: asyncio.create_task(self.apply_tune_offset()))
        scan_layout.addWidget(self.apply_offset_btn)

        scan_layout.addStretch()
        root.addWidget(scan_frame)

        # ═══════════════════════════════════════════════════════════════
        # BOTTOM — Monitored channels (expands to fill remaining space)
        # ═══════════════════════════════════════════════════════════════
        root.addWidget(QLabel("Monitored Channels:"))

        # 7 columns: Channel | Freq | Squelch | Sink | Tone | Signal | Remove
        self.ch_table = QTableWidget(0, 7)
        self.ch_table.setHorizontalHeaderLabels([
            "Channel", "Freq (MHz)", "Squelch", "Sink", "Tone Squelch", "Signal", "Remove"
        ])
        hdr = self.ch_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.ch_table.setColumnWidth(1, 210)
        self.ch_table.setColumnWidth(2, 140)
        self.ch_table.setColumnWidth(4, 195)
        self.ch_table.setColumnWidth(5, 100)
        self.ch_table.verticalHeader().setVisible(False)
        self.ch_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ch_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ch_table.setAlternatingRowColors(True)
        root.addWidget(self.ch_table, stretch=1)  # stretch=1 so it fills remaining space

        # ── Activity log ──────────────────────────────────────────────
        activity_hdr = QHBoxLayout()
        activity_hdr.addWidget(QLabel("Channel Activity"))
        self.activity_filter_combo = QComboBox()
        self.activity_filter_combo.addItem("All dongles")
        self.activity_filter_combo.currentTextChanged.connect(lambda _: self._render_activity())
        activity_hdr.addWidget(self.activity_filter_combo)
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self.clear_activity)
        activity_hdr.addWidget(clear_btn)
        activity_hdr.addStretch()
        root.addLayout(activity_hdr)

        self.activity_box = QPlainTextEdit()
        self.activity_box.setReadOnly(True)
        self.activity_box.setMaximumHeight(120)
        root.addWidget(self.activity_box)

        # Timer to refresh per-channel signal column without rebuilding the table
        self._signal_timer = QtCore.QTimer(self)
        self._signal_timer.setInterval(600)
        self._signal_timer.timeout.connect(self._update_channel_signals)
        self._signal_timer.start()

    # ------------------------------------------------------------------
    # Dongle helpers
    # ------------------------------------------------------------------

    def _selected_dongle_name(self) -> str:
        """Internal (config) name of the currently selected dongle."""
        return (self.dongle_combo.currentData() or self.dongle_combo.currentText() or "").strip()

    def _get_dongle_label(self, internal_name: str) -> str:
        """Return human-readable label for a dongle, falling back to its internal name."""
        cfg = self.app.device_manager.config_manager.config
        for d in cfg.get("dongles", []):
            if d.get("name") == internal_name:
                return d.get("label") or internal_name
        return internal_name

    def _rename_dongle(self):
        """Persist a friendly label for the selected dongle to config."""
        internal = self._selected_dongle_name()
        if not internal:
            return
        new_label = self.label_edit.text().strip()
        dm = self.app.device_manager
        cfg = dm.config_manager.config
        for d in cfg.get("dongles", []):
            if d.get("name") == internal:
                if new_label:
                    d["label"] = new_label
                else:
                    d.pop("label", None)
                break
        dm.config_manager.save()
        self._refresh_dongle_combo(preferred=internal)
        self.append_activity_text(
            f"Renamed {internal} → '{new_label or internal}'",
            dongle=internal,
        )

    def _refresh_dongle_combo(self, preferred: str | None = None):
        """Rebuild dongle combo showing friendly labels; store internal names as userData."""
        current = preferred or self._selected_dongle_name()
        dongles = list(self.app.device_manager.dongles.keys())

        self.dongle_combo.blockSignals(True)
        self.dongle_combo.clear()
        for internal in dongles:
            label = self._get_dongle_label(internal)
            self.dongle_combo.addItem(label, userData=internal)

        restored = False
        for i in range(self.dongle_combo.count()):
            if self.dongle_combo.itemData(i) == current:
                self.dongle_combo.setCurrentIndex(i)
                restored = True
                break
        if not restored and self.dongle_combo.count():
            self.dongle_combo.setCurrentIndex(0)
        self.dongle_combo.blockSignals(False)

        self._sync_dongle_header()

    def _sync_dongle_header(self):
        """Sync gain slider, label_edit, and offset for the currently selected dongle."""
        internal = self._selected_dongle_name()
        recv = self.app.device_manager.dongles.get(internal)

        gain = int(getattr(recv, "gain", 0)) if recv else 0
        self.gain_slider.blockSignals(True)
        self.gain_slider.setValue(gain)
        self.gain_slider.blockSignals(False)
        self.gain_label.setText(f"{gain} dB")

        self.label_edit.setText(self._get_dongle_label(internal) if internal else "")

        offset = 0
        if recv is not None:
            try:
                offset = int(round(float(getattr(recv, "tune_offset_hz", 0.0) or 0.0)))
            except Exception:
                pass
        self.tune_offset_input.setValue(offset)

        self.signal_label.setText("Signal: —")
        self.signal_label.setStyleSheet(
            "padding:2px 10px; border:1px solid #29445b; border-radius:10px; background:#0d2231;"
        )

    def _on_dongle_changed(self, idx: int):
        if idx < 0:
            return
        self._sync_dongle_header()
        self._refresh_channel_table()
        self._refresh_preset_combo()
        self._update_button_states()

    # ------------------------------------------------------------------
    # Channel table
    # ------------------------------------------------------------------

    def _refresh_channel_table(self):
        """Rebuild the active-channels table for the selected dongle."""
        internal = self._selected_dongle_name()
        recv = self.app.device_manager.dongles.get(internal)

        self.ch_table.setRowCount(0)
        if recv is None or not hasattr(recv, "channels"):
            return

        sink_opts = self._sink_options or ["default"]

        for row, (ch_id, ch) in enumerate(recv.channels.items()):
            self.ch_table.insertRow(row)

            # Col 0 — Channel name
            self.ch_table.setItem(row, 0, QTableWidgetItem(ch_id))

            # Col 1 — Freq spinbox + nudge buttons
            freq_input = QDoubleSpinBox()
            freq_input.setRange(0.01, 3000.0)
            freq_input.setDecimals(6)
            freq_input.setSingleStep(0.0125)
            freq_input.setValue(ch.frequency / 1e6)
            freq_input.editingFinished.connect(
                lambda dn=internal, cid=ch_id, fe=freq_input:
                    asyncio.create_task(self.retune_channel_live(dn, cid, fe.value()))
            )

            down_btn = QPushButton("−")
            down_btn.setMaximumWidth(24)
            down_btn.clicked.connect(
                lambda _, dn=internal, cid=ch_id, fe=freq_input:
                    self._nudge_freq(dn, cid, fe, -1)
            )
            up_btn = QPushButton("+")
            up_btn.setMaximumWidth(24)
            up_btn.clicked.connect(
                lambda _, dn=internal, cid=ch_id, fe=freq_input:
                    self._nudge_freq(dn, cid, fe, +1)
            )

            freq_cell = QWidget()
            fl = QHBoxLayout(freq_cell)
            fl.setContentsMargins(2, 0, 2, 0)
            fl.addWidget(down_btn)
            fl.addWidget(freq_input)
            fl.addWidget(up_btn)
            self.ch_table.setCellWidget(row, 1, freq_cell)

            # Col 2 — Squelch knob + value label
            sq_val = int(getattr(ch.squelch, "threshold_db", -50))
            squelch_knob = QDial()
            squelch_knob.setNotchesVisible(True)
            squelch_knob.setWrapping(False)
            squelch_knob.setRange(-120, 0)
            squelch_knob.setValue(sq_val)
            squelch_knob.setFixedSize(46, 46)
            sq_label = QLabel(f"{sq_val} dB")
            sq_label.setMinimumWidth(52)
            squelch_knob.valueChanged.connect(lambda v, lbl=sq_label: lbl.setText(f"{v} dB"))
            squelch_knob.sliderReleased.connect(
                lambda dn=internal, cid=ch_id, sk=squelch_knob:
                    asyncio.create_task(self.set_squelch_live(dn, cid, sk.value()))
            )
            sq_cell = QWidget()
            sq_layout = QHBoxLayout(sq_cell)
            sq_layout.setContentsMargins(2, 0, 2, 0)
            sq_layout.addWidget(squelch_knob)
            sq_layout.addWidget(sq_label)
            self.ch_table.setCellWidget(row, 2, sq_cell)

            # Col 3 — Sink combo (immediate update on change)
            sink_combo = QComboBox()
            sink_combo.addItems(sink_opts)
            current_sink = getattr(ch, "sink", "default") or "default"
            if sink_combo.findText(current_sink) < 0:
                sink_combo.addItem(current_sink)
            sink_combo.setCurrentText(current_sink)
            sink_combo.currentTextChanged.connect(
                lambda s, dn=internal, cid=ch_id:
                    self._apply_sink_change(dn, cid, s)
            )
            self.ch_table.setCellWidget(row, 3, sink_combo)

            # Col 4 — Tone squelch (editable: type + value)
            tone_type_cur = getattr(ch.tone, "tone_type", None) or "None"
            tone_val_cur  = getattr(ch.tone, "tone_value", None) or 0.0

            tone_type_combo = QComboBox()
            tone_type_combo.addItems(["None", "PL", "DPL"])
            tone_type_combo.setCurrentText(tone_type_cur if tone_type_cur else "None")
            tone_type_combo.setMaximumWidth(60)

            tone_val_spin = QDoubleSpinBox()
            tone_val_spin.setRange(0.0, 999.0)  # DCS codes up to 754 octal (492 dec); PL up to 254.1 Hz
            tone_val_spin.setDecimals(1)
            tone_val_spin.setValue(float(tone_val_cur))
            tone_val_spin.setMaximumWidth(80)
            tone_val_spin.setEnabled(tone_type_cur != "None")
            tone_val_spin.setToolTip("Hz for PL (e.g. 88.5); DCS code for DPL (e.g. 466)")

            def _on_tone_type_change(text, dn=internal, cid=ch_id,
                                     tvs=tone_val_spin):
                tvs.setEnabled(text != "None")
                self._apply_tone_change(dn, cid, text, tvs.value())

            def _on_tone_val_change(val, dn=internal, cid=ch_id,
                                    ttc=tone_type_combo):
                self._apply_tone_change(dn, cid, ttc.currentText(), val)

            tone_type_combo.currentTextChanged.connect(_on_tone_type_change)
            tone_val_spin.editingFinished.connect(
                lambda dn=internal, cid=ch_id,
                       ttc=tone_type_combo, tvs=tone_val_spin:
                    _on_tone_val_change(tvs.value(), dn, cid, ttc)
            )

            tone_cell = QWidget()
            tone_layout = QHBoxLayout(tone_cell)
            tone_layout.setContentsMargins(2, 0, 2, 0)
            tone_layout.addWidget(tone_type_combo)
            tone_layout.addWidget(tone_val_spin)
            self.ch_table.setCellWidget(row, 4, tone_cell)

            # Col 5 — Signal (placeholder; updated by _signal_timer)
            sig_item = QTableWidgetItem("—")
            sig_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.ch_table.setItem(row, 5, sig_item)

            # Col 6 — Remove button
            rm_btn = QPushButton("✕")
            rm_btn.setMaximumWidth(32)
            rm_btn.setToolTip(f"Remove {ch_id}")
            rm_btn.clicked.connect(
                lambda _, dn=internal, cid=ch_id:
                    asyncio.create_task(self._remove_channel_row(dn, cid))
            )
            self.ch_table.setCellWidget(row, 6, rm_btn)

            self.ch_table.setRowHeight(row, 50)

    def _nudge_freq(self, dongle: str, channel: str, freq_input: QDoubleSpinBox, direction: int):
        new_val = freq_input.value() + direction * freq_input.singleStep()
        freq_input.setValue(new_val)
        asyncio.create_task(self.retune_channel_live(dongle, channel, new_val))

    def _apply_tone_change(self, dongle: str, channel: str,
                           tone_type: str, tone_value: float):
        """Immediately update tone squelch on the live channel and persist."""
        try:
            dm = self.app.device_manager
            recv = dm.dongles.get(dongle)
            if recv is None:
                return
            ch = recv.channels.get(channel)
            if ch is None:
                return
            t_type = None if tone_type == "None" else tone_type
            t_val  = tone_value if t_type is not None else None
            ch.tone.tone_type  = t_type
            ch.tone.tone_value = t_val
            # Reset accumulator so the new config takes effect immediately
            ch.tone._buf = __import__("numpy").zeros(0, dtype="float32")
            ch.tone._new_since_last = 0
            ch.tone._last_result = True
            self._persist_channel_fields(dongle, channel,
                                         {"tone_type": t_type, "tone_value": t_val})
            dm.config_manager.save()
            self.app.log_tab.append_log(
                f"[UI] {dongle}/{channel} tone → {t_type or 'None'} {t_val or ''}"
            )
            self.append_activity_text(
                f"{channel} tone → {t_type or 'None'}"
                + (f" {t_val}" if t_val is not None else ""),
                dongle=dongle,
            )
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Tone change failed: {e}")

    def _apply_sink_change(self, dongle: str, channel: str, sink: str):
        """Immediately update sink on channel object and persist."""
        try:
            dm = self.app.device_manager
            recv = dm.dongles.get(dongle)
            if recv is None:
                return
            ch = recv.channels.get(channel)
            if ch is None:
                return
            ch.set_sink(sink)
            self._persist_channel_fields(dongle, channel, {"sink": sink})
            dm.config_manager.save()
            self.app.log_tab.append_log(f"[UI] {dongle}/{channel} sink → {sink}")
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Sink change failed: {e}")

    async def _remove_channel_row(self, dongle: str, channel: str):
        recv = self.app.device_manager.dongles.get(dongle)
        if recv is None:
            self.append_activity_text("Remove failed: dongle not connected", dongle=dongle, level="ERROR")
            return
        if channel not in recv.channels:
            self.append_activity_text(f"{channel} is no longer active", dongle=dongle, level="WARN")
            self._refresh_channel_table()
            return
        try:
            await recv.remove_channel(channel)
            self.app.log_tab.append_log(f"[UI] Removed {dongle}/{channel}")
            self.append_activity_text(f"Removed {channel}", dongle=dongle)
            self._refresh_channel_table()
            self._refresh_preset_combo()
        except Exception as e:
            self.append_activity_text(f"Remove failed: {e}", dongle=dongle, level="ERROR")

    def _update_channel_signals(self):
        """Refresh the Signal column (col 5) from each channel's smoothed squelch power."""
        internal = self._selected_dongle_name()
        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            return

        ch_ids = list(recv.channels.keys())
        for row in range(self.ch_table.rowCount()):
            name_item = self.ch_table.item(row, 0)
            if name_item is None:
                continue
            ch_id = name_item.text()
            ch = recv.channels.get(ch_id)
            if ch is None:
                continue
            power = getattr(ch.squelch, "_smoothed_power_db", None)
            if power is None:
                continue
            strong = power > float(getattr(ch.squelch, "threshold_db", -50))
            text = f"{power:.1f} dB"
            item = self.ch_table.item(row, 5)
            if item is None:
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.ch_table.setItem(row, 5, item)
            else:
                item.setText(text)
            item.setForeground(
                QtGui.QColor("#59e39f") if strong
                else QtGui.QColor("#9ab0c4")
            )

    # ------------------------------------------------------------------
    # Preset combo
    # ------------------------------------------------------------------

    def _refresh_preset_combo(self):
        """Rebuild channel_combo from presets; ● prefix if already active."""
        internal = self._selected_dongle_name()
        recv = self.app.device_manager.dongles.get(internal)

        prev_data = self.channel_combo.currentData()
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()

        if recv is not None:
            preset_names: list[str] = []
            if hasattr(recv, "presets"):
                preset_names = recv.presets.list_presets()
            if not preset_names and hasattr(recv, "channels"):
                preset_names = list(recv.channels.keys())

            active_ids = set(recv.channels.keys()) if hasattr(recv, "channels") else set()
            for name in preset_names:
                label = f"● {name}" if name in active_ids else name
                self.channel_combo.addItem(label, userData=name)

        for i in range(self.channel_combo.count()):
            if self.channel_combo.itemData(i) == prev_data:
                self.channel_combo.setCurrentIndex(i)
                break

        self.channel_combo.blockSignals(False)

    # ------------------------------------------------------------------
    # Button state
    # ------------------------------------------------------------------

    def _update_button_states(self):
        has_dongle = bool(self._selected_dongle_name())
        has_preset = self.channel_combo.count() > 0
        self.tune_btn.setEnabled(has_dongle and has_preset)
        self.add_to_block_btn.setEnabled(has_dongle and has_preset)
        self.direct_tune_btn.setEnabled(has_dongle)
        self.save_btn.setEnabled(has_dongle)
        self.apply_offset_btn.setEnabled(has_dongle)
        self.scan_start_btn.setEnabled(has_dongle)
        self.scan_stop_btn.setEnabled(has_dongle)
        self.scan_noaa_btn.setEnabled(has_dongle)
        self.rename_btn.setEnabled(has_dongle)
        self.gain_slider.setEnabled(has_dongle)

    # ------------------------------------------------------------------
    # Public API (called from app.py on receiver events)
    # ------------------------------------------------------------------

    def refresh_table(self):
        """Refresh all controls. Called on receiver connect / disconnect events."""
        self._sink_options = self._discover_sink_options()
        self._refresh_dongle_combo()
        self._refresh_channel_table()
        self._refresh_preset_combo()
        self._refresh_activity_filter_options()
        self._update_button_states()

    def update_signal(self, data: dict):
        """Update signal strength label for the currently selected dongle only."""
        dongle = data.get("dongle")
        power = data.get("power")
        if power is None or dongle != self._selected_dongle_name():
            return
        strong = power > -45
        self.signal_label.setText(f"Signal: {power:.1f} dB")
        self.signal_label.setStyleSheet(
            "padding:2px 10px; border:1px solid #2b5f3d; border-radius:10px; "
            "background:#123121; color:#7ff0b2;"
            if strong else
            "padding:2px 10px; border:1px solid #29445b; border-radius:10px; background:#0d2231;"
        )

    def append_activity_event(self, data: dict):
        dongle = str(data.get("dongle", "unknown"))
        message = str(data.get("message", ""))
        level = str(data.get("level", "info")).upper()
        ts = QtCore.QDateTime.currentDateTime().toString("HH:mm:ss")
        self._activity_items.append((dongle, f"[{ts}] [{level}] [{dongle}] {message}"))
        self._render_activity()

    def append_activity_text(self, text: str, dongle: str | None = None, level: str = "INFO"):
        ts = QtCore.QDateTime.currentDateTime().toString("HH:mm:ss")
        d = dongle or self._selected_dongle_name() or "ui"
        self._activity_items.append((d, f"[{ts}] [{level}] [{d}] {text}"))
        self._render_activity()

    def _render_activity(self):
        selected = self.activity_filter_combo.currentText().strip()
        lines = [
            line for dongle, line in self._activity_items
            if selected == "All dongles" or dongle == selected
        ]
        self.activity_box.setPlainText("\n".join(lines))
        self.activity_box.verticalScrollBar().setValue(
            self.activity_box.verticalScrollBar().maximum()
        )

    def clear_activity(self):
        self._activity_items.clear()
        self.activity_box.clear()

    def _refresh_activity_filter_options(self):
        current = self.activity_filter_combo.currentText()
        names = ["All dongles", *sorted(self.app.device_manager.dongles.keys())]
        self.activity_filter_combo.blockSignals(True)
        self.activity_filter_combo.clear()
        self.activity_filter_combo.addItems(names)
        if current in names:
            self.activity_filter_combo.setCurrentText(current)
        self.activity_filter_combo.blockSignals(False)
        self._render_activity()

    # ------------------------------------------------------------------
    # Gain & squelch (immediate)
    # ------------------------------------------------------------------

    def _on_gain_released(self):
        internal = self._selected_dongle_name()
        if internal:
            asyncio.create_task(self.set_gain(internal, self.gain_slider.value()))

    async def set_gain(self, dongle: str, gain: int):
        try:
            await self.app.device_manager.set_gain(dongle, gain)
            dm = self.app.device_manager
            cfg = dm.config_manager.config
            for d in cfg.get("dongles", []):
                if d.get("name") == dongle:
                    d["gain"] = gain
            dm.config_manager.save()
            self.app.log_tab.append_log(f"[UI] Set {dongle} gain → {gain} dB")
            self.append_activity_text(f"Gain → {gain} dB", dongle=dongle)
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Gain update failed: {e}")
            self.append_activity_text(f"Gain update failed: {e}", dongle=dongle, level="ERROR")

    async def set_squelch_live(self, dongle: str, channel: str, squelch: int):
        try:
            dm = self.app.device_manager
            ch = dm.dongles[dongle].channels[channel]
            ch.squelch.threshold_db = float(squelch)
            self._persist_channel_fields(dongle, channel, {"squelch": float(squelch)})
            dm.config_manager.save()
            self.app.log_tab.append_log(f"[UI] {dongle}/{channel} squelch → {squelch} dB")
            self.append_activity_text(f"{channel} squelch → {squelch} dB", dongle=dongle)
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Squelch update failed: {e}")
            self.append_activity_text(f"Squelch update failed: {e}", dongle=dongle, level="ERROR")

    # ------------------------------------------------------------------
    # Tune operations
    # ------------------------------------------------------------------

    async def retune_channel_live(self, dongle: str, channel: str, freq_mhz: float):
        try:
            dm = self.app.device_manager
            await dm.retune_channel(dongle, channel, freq_mhz)
            self._persist_channel_fields(dongle, channel, {"frequency": freq_mhz * 1e6})
            dm.config_manager.save()
            self.app.log_tab.append_log(f"[UI] Retuned {dongle}/{channel} → {freq_mhz:.6f} MHz")
            self.append_activity_text(f"Retuned {channel} → {freq_mhz:.6f} MHz", dongle=dongle)
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Live retune failed: {e}")
            self.append_activity_text(f"Live retune failed for {channel}: {e}", dongle=dongle, level="ERROR")

    async def tune_selected_channel(self):
        internal = self._selected_dongle_name()
        channel_name = (self.channel_combo.currentData() or self.channel_combo.currentText() or "").strip()
        if not internal or not channel_name:
            return

        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            self.append_activity_text("Tune failed: dongle not connected", dongle=internal, level="ERROR")
            return

        try:
            recv.presets.load_presets()
            await recv.set_channel(channel_name)
            if channel_name not in recv.channels:
                raise RuntimeError(
                    f"Preset '{channel_name}' was not activated (active={list(recv.channels.keys())})"
                )
            self.app.log_tab.append_log(f"[UI] Tuned {internal} → preset {channel_name}")
            self.append_activity_text(f"Tuned preset {channel_name}", dongle=internal)
            self._refresh_channel_table()
            self._refresh_preset_combo()
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Tune failed for {internal}/{channel_name}: {e}")
            self.append_activity_text(f"Tune failed for {channel_name}: {e}", dongle=internal, level="ERROR")

    async def add_channel_to_block(self):
        internal = self._selected_dongle_name()
        channel_name = (self.channel_combo.currentData() or self.channel_combo.currentText() or "").strip()
        if not internal or not channel_name:
            return

        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            self.append_activity_text("Add to block failed: dongle not connected", dongle=internal, level="ERROR")
            return

        try:
            recv.presets.load_presets()
            await recv.add_preset_to_block(channel_name)
            if not recv.channels:
                await recv.set_channel(channel_name)

            active = list(recv.channels.keys())
            if not active:
                raise RuntimeError("No active channels after add-to-block")

            self.app.log_tab.append_log(
                f"[UI] Added {channel_name} to block on {internal} — active: {active}"
            )
            self.append_activity_text(f"Block: {active}", dongle=internal)
            self._refresh_channel_table()
            self._refresh_preset_combo()
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Add to block failed: {e}")
            self.append_activity_text(f"Add to block failed: {e}", dongle=internal, level="ERROR")

    async def tune_direct_frequency(self):
        internal = self._selected_dongle_name()
        if not internal:
            return

        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            self.append_activity_text("Direct tune failed: dongle not connected", dongle=internal, level="ERROR")
            return

        freq_mhz = self.direct_freq_input.value()

        try:
            if not recv.channels:
                # No active channel — create a scratch one
                await recv.add_channel({
                    "id": "manual",
                    "frequency": freq_mhz * 1e6,
                    "squelch": -50.0,
                    "tone_type": None,
                    "tone_value": None,
                    "sink": "default",
                })
            else:
                # Retune the first active channel to the requested frequency
                first_ch_id = next(iter(recv.channels))
                await self.app.device_manager.retune_channel(internal, first_ch_id, freq_mhz)

            self.app.log_tab.append_log(f"[UI] Direct tuned {internal} → {freq_mhz:.6f} MHz")
            self.append_activity_text(f"Direct tuned → {freq_mhz:.6f} MHz", dongle=internal)
            self._refresh_channel_table()
            self._refresh_preset_combo()
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Direct tune failed for {internal}: {e}")
            self.append_activity_text(f"Direct tune failed: {e}", dongle=internal, level="ERROR")

    def save_current_channel(self):
        internal = self._selected_dongle_name()
        if not internal:
            self.append_activity_text("Save preset failed: no dongle selected", level="ERROR")
            return

        recv = self.app.device_manager.dongles.get(internal)
        if recv is None or not recv.channels:
            self.append_activity_text("Save preset failed: no active channel", dongle=internal, level="ERROR")
            return

        channel_name = (self.channel_combo.currentData() or self.channel_combo.currentText() or "").strip()
        active_channel = recv.channels.get(channel_name) or next(iter(recv.channels.values()))

        preset_name = self.save_name_input.text().strip() or active_channel.id
        recv.presets.add_preset(
            name=preset_name,
            frequency=active_channel.frequency,
            squelch=active_channel.squelch.threshold_db,
            tone_type=active_channel.tone.tone_type,
            tone_value=active_channel.tone.tone_value,
            sink=getattr(active_channel, "sink", "default"),
        )
        self.save_name_input.setText(preset_name)
        self.app.log_tab.append_log(f"[UI] Saved preset {preset_name} for {internal}")
        self.append_activity_text(f"Saved preset {preset_name}", dongle=internal)
        self._refresh_preset_combo()

    # ------------------------------------------------------------------
    # Offset
    # ------------------------------------------------------------------

    async def apply_tune_offset(self):
        internal = self._selected_dongle_name()
        if not internal:
            return

        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            self.append_activity_text("Tune offset failed: dongle not connected", dongle=internal, level="ERROR")
            return

        offset_hz = int(self.tune_offset_input.value())
        recv.tune_offset_hz = float(offset_hz)

        dm = self.app.device_manager
        cfg = dm.config_manager.config
        for d in cfg.get("dongles", []):
            if d.get("name") == internal:
                d["tune_offset_hz"] = offset_hz
                break
        dm.config_manager.save()

        # Re-issue tune so the new offset takes effect immediately.
        try:
            if recv.channels:
                first_id = next(iter(recv.channels))
                ch = recv.channels[first_id]
                await dm.retune_channel(internal, first_id, float(ch.frequency) / 1e6)
        except Exception as e:
            self.app.log_tab.append_log(f"[UI] Retune after offset failed: {e}")

        self.app.log_tab.append_log(f"[UI] Set {internal} tune offset → {offset_hz:+d} Hz")
        self.append_activity_text(f"Offset → {offset_hz:+d} Hz", dongle=internal)

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------

    def apply_noaa_preset(self):
        self.scan_center_input.setValue(162.4755)
        self.scan_span_input.setValue(75.0)
        self.scan_step_input.setValue(12.5)
        self.scan_dwell_input.setValue(180)
        self.scan_hold_input.setValue(3500)
        self.tune_offset_input.setValue(0)
        self.append_activity_text("Loaded NOAA preset: center=162.4755 MHz  span=75 kHz")

    async def start_scan_around(self):
        internal = self._selected_dongle_name()
        if not internal:
            return

        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            self.append_activity_text("Scan failed: dongle not connected", dongle=internal, level="ERROR")
            return

        center_mhz = float(self.scan_center_input.value())
        span_khz = float(self.scan_span_input.value())
        step_khz = float(self.scan_step_input.value())
        dwell_ms = int(self.scan_dwell_input.value())
        hold_ms = int(self.scan_hold_input.value())

        if span_khz < step_khz:
            span_khz = step_khz
            self.scan_span_input.setValue(span_khz)

        # Squelch guard — very tight squelch blocks all scan hits.
        try:
            if getattr(recv, "channels", None):
                ch = next(iter(recv.channels.values()))
                if float(getattr(ch.squelch, "threshold_db", -50.0)) > -20.0:
                    ch.squelch.threshold_db = -45.0
                    self.append_activity_text(
                        "Squelch was too tight; auto-set to -45 dB",
                        dongle=internal,
                        level="WARN",
                    )
        except Exception:
            pass

        # Offset guard
        try:
            offset_hz = int(round(float(getattr(recv, "tune_offset_hz", 0.0) or 0.0)))
        except Exception:
            offset_hz = 0
        if abs(offset_hz) >= 50_000:
            self.append_activity_text(
                f"Warning: tune offset is {offset_hz:+d} Hz — consider 0 for scan.",
                dongle=internal,
                level="WARN",
            )

        try:
            await recv.start_scan_range(
                center_mhz=center_mhz,
                span_khz=span_khz,
                step_khz=step_khz,
                dwell_ms=dwell_ms,
                hold_ms=hold_ms,
            )
            self.append_activity_text(
                f"Scan started: center={center_mhz:.4f} MHz  "
                f"span={span_khz:.1f} kHz  step={step_khz:.3f} kHz",
                dongle=internal,
            )
        except Exception as e:
            self.append_activity_text(f"Scan start failed: {e}", dongle=internal, level="ERROR")

    async def stop_scan(self):
        internal = self._selected_dongle_name()
        if not internal:
            return
        recv = self.app.device_manager.dongles.get(internal)
        if recv is None:
            return
        await recv.stop_scan()
        self.append_activity_text("Scan stopped", dongle=internal)

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _persist_channel_fields(self, dongle: str, channel: str, updates: dict):
        dm = self.app.device_manager
        recv = dm.dongles.get(dongle)
        if recv is None:
            return
        cfg = dm.config_manager.config
        for d in cfg.get("dongles", []):
            name_match = d.get("name") == dongle
            host_match = d.get("host") == getattr(recv, "host", None)
            try:
                port_match = int(d.get("port", -1)) == int(getattr(recv, "port", -2))
            except Exception:
                port_match = False
            if not (name_match or (host_match and port_match)):
                continue
            for c in d.get("channels", []):
                if c.get("name") == channel or c.get("id") == channel:
                    c.update(updates)
                    return

    def _discover_sink_options(self) -> list[str]:
        options = ["default"]
        try:
            result = subprocess.run(
                ["pactl", "list", "short", "sinks"],
                capture_output=True, text=True, timeout=2, check=False,
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 2:
                        name = parts[1].strip()
                        if name and name not in options:
                            options.append(name)
        except Exception:
            pass

        if sd is not None:
            try:
                for device in sd.query_devices():
                    if device.get("max_output_channels", 0) > 0:
                        name = str(device.get("name", "")).strip()
                        if name and name not in options:
                            options.append(name)
            except Exception:
                pass

        return options
