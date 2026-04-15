"""
squelch.py
Signal squelch gate and measurement utilities.
"""

import numpy as np
import logging

log = logging.getLogger("SquelchGate")


class SquelchGate:
    """Power-based squelch controller with hysteresis."""

    def __init__(self, threshold_db: float = -45.0, hysteresis_db: float = 2.0):
        self.threshold_db = threshold_db
        self.hysteresis_db = hysteresis_db
        self.state_open = False
        self._smoothed_power_db: float | None = None
        self._hang_counter = 0
        self.hang_blocks = 6
        self.smoothing = 0.2

    def measure_power(self, samples: np.ndarray) -> float:
        """Return signal power in dBFS."""
        if samples.size == 0:
            return -120.0
        if np.iscomplexobj(samples):
            rms = np.sqrt(np.mean(np.abs(samples) ** 2))
        else:
            rms = np.sqrt(np.mean(samples ** 2))
        power = 20 * np.log10(rms + 1e-12)
        return float(power)

    def update_from_power(self, power_db: float) -> bool:
        """Update squelch state from a pre-computed power_db value (skip re-measurement)."""
        if self._smoothed_power_db is None:
            self._smoothed_power_db = power_db
        else:
            self._smoothed_power_db = ((1.0 - self.smoothing) * self._smoothed_power_db
                                       + self.smoothing * power_db)
        p = self._smoothed_power_db
        if not self.state_open and p > self.threshold_db:
            self.state_open = True
            self._hang_counter = self.hang_blocks
            log.debug("Squelch OPEN (%.2f dB > %.2f)", p, self.threshold_db)
        elif self.state_open:
            if p < (self.threshold_db - self.hysteresis_db):
                if self._hang_counter > 0:
                    self._hang_counter -= 1
                else:
                    self.state_open = False
                    log.debug("Squelch CLOSE (%.2f dB < %.2f)", p, self.threshold_db)
            else:
                self._hang_counter = self.hang_blocks
        return self.state_open

    def update(self, samples: np.ndarray) -> bool:
        """
        Evaluate signal power and update squelch state.
        Returns True if squelch is OPEN.
        """
        power_db = self.measure_power(samples)
        if self._smoothed_power_db is None:
            self._smoothed_power_db = power_db
        else:
            alpha = self.smoothing
            self._smoothed_power_db = ((1.0 - alpha) * self._smoothed_power_db) + (alpha * power_db)

        p = self._smoothed_power_db

        if not self.state_open and p > self.threshold_db:
            self.state_open = True
            self._hang_counter = self.hang_blocks
            log.debug("Squelch OPEN (%.2f dB > %.2f)", p, self.threshold_db)
        elif self.state_open:
            if p < (self.threshold_db - self.hysteresis_db):
                if self._hang_counter > 0:
                    self._hang_counter -= 1
                else:
                    self.state_open = False
                    log.debug("Squelch CLOSE (%.2f dB < %.2f)", p, self.threshold_db)
            else:
                self._hang_counter = self.hang_blocks
        return self.state_open
