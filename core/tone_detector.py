"""
tone_detector.py
Tone squelch (CTCSS/PL and DCS/DPL) detection utilities.
"""

import numpy as np
import logging

log = logging.getLogger("ToneDetector")


class ToneDetector:
    """Detects continuous subaudible (CTCSS/PL) or digital (DCS/DPL) tones.

    Audio arrives in small chunks (~3–10 ms each).  This class accumulates
    chunks in a rolling buffer and re-runs the detector every DETECT_STEP_S
    seconds so it sees a full DETECT_WINDOW_S window.  Between detection
    runs the last result is returned so audio is not interrupted mid-burst.
    """

    # How much audio to analyse each run (seconds)
    DETECT_WINDOW_S = 0.35
    # Minimum new audio before re-running the detector (seconds)
    DETECT_STEP_S = 0.08
    # Normalised magnitude threshold — tune if too sensitive or not sensitive enough
    CTCSS_THRESHOLD = 0.018
    DCS_THRESHOLD   = 0.015

    def __init__(self, tone_type: str | None = None,
                 tone_value: float | None = None,
                 sample_rate: int = 48_000):
        self.tone_type  = tone_type    # "PL", "DPL", or None
        self.tone_value = tone_value   # Hz for PL; octal DCS code (as int) for DPL
        self.sample_rate = sample_rate

        # Rolling audio accumulator
        self._window_samples = max(1, int(self.DETECT_WINDOW_S * sample_rate))
        self._step_samples   = max(1, int(self.DETECT_STEP_S   * sample_rate))
        self._buf: np.ndarray = np.zeros(0, dtype=np.float32)
        self._new_since_last: int = 0

        # Seed as True so the squelch opens immediately when no tone is
        # configured and we haven't accumulated enough audio yet.
        self._last_result: bool = True

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def match(self, audio: np.ndarray) -> bool:
        """Accumulate *audio* and return True when the configured tone is present.

        Returns the last detection result when there is not yet enough audio
        for a fresh analysis run.  With no tone configured always returns True.
        """
        if self.tone_type is None:
            return True

        # Accumulate
        self._buf = np.concatenate([self._buf, audio.astype(np.float32)])
        # Keep buffer to 2× window to bound memory
        max_buf = self._window_samples * 2
        if len(self._buf) > max_buf:
            self._buf = self._buf[-max_buf:]
        self._new_since_last += len(audio)

        # Only re-analyse after _step_samples of new audio have arrived
        if self._new_since_last < self._step_samples:
            return self._last_result
        self._new_since_last = 0

        # Need a full window before we can make a reliable decision
        if len(self._buf) < self._window_samples:
            return self._last_result

        buf = self._buf[-self._window_samples:]

        if self.tone_type == "PL":
            self._last_result = self._detect_ctcss(buf)
        elif self.tone_type == "DPL":
            self._last_result = self._detect_dcs(buf)

        return self._last_result

    # ------------------------------------------------------------------
    # Internal detection
    # ------------------------------------------------------------------

    def _goertzel_magnitude(self, buf: np.ndarray, freq: float) -> float:
        """Return normalised single-bin DFT magnitude at *freq* Hz.

        Uses a vectorised numpy dot-product instead of a Python loop.
        Normalised by N*RMS so the threshold is independent of signal level.
        """
        N = len(buf)
        if N == 0 or freq <= 0.0:
            return 0.0
        n = np.arange(N, dtype=np.float64)
        x = buf.astype(np.float64)
        magnitude = abs(np.dot(x, np.exp(-2j * np.pi * freq * n / self.sample_rate)))
        rms = float(np.sqrt(np.mean(x ** 2))) + 1e-10
        return float(magnitude) / (N * rms)

    def _detect_ctcss(self, buf: np.ndarray) -> bool:
        """Return True when the configured PL (CTCSS) tone is present."""
        if self.tone_value is None:
            return True
        mag = self._goertzel_magnitude(buf, float(self.tone_value))
        result = mag > self.CTCSS_THRESHOLD
        log.debug("CTCSS %.1f Hz  mag=%.5f  thresh=%.5f  → %s",
                  self.tone_value, mag, self.CTCSS_THRESHOLD, result)
        return result

    def _detect_dcs(self, buf: np.ndarray) -> bool:
        """Return True when a DCS (134.4 Hz) subcarrier is present in the sub-audible band.

        Full Golay-code decoding is not implemented yet.  Instead we confirm
        that the 134.4 Hz DCS bit-clock carrier is present, which distinguishes
        a DCS-encoded channel from an unkeyed one.  This correctly gates
        receive when the transmitter is not sending — the most important job
        of DCS squelch in a scanner context.

        A false-positive on a different code can only occur when another
        DCS-encoded transmitter is active on the same channel, which is
        unusual in a scanner context.
        """
        # DCS data rate is 134.4 bps; its spectral energy sits at 134.4 Hz.
        mag = self._goertzel_magnitude(buf, 134.4)
        result = mag > self.DCS_THRESHOLD
        log.debug("DCS subcarrier 134.4 Hz  mag=%.5f  thresh=%.5f  → %s",
                  mag, self.DCS_THRESHOLD, result)
        return result
