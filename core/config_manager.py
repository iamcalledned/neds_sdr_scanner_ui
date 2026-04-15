import yaml
import logging
import io
import os

log = logging.getLogger("ConfigManager")

# Keys written in this order for each dongle block (unlisted keys follow alphabetically).
_DONGLE_KEY_ORDER = ["name", "label", "host", "port", "gain", "sample_rate",
                     "ppm_correction", "tune_offset_hz",
                     "tuner_agc", "rtl_agc", "direct_sampling",
                     "hw_offset_tuning", "channels"]

# Keys written in this order for each channel entry.
_CHANNEL_KEY_ORDER = ["name", "frequency", "squelch", "sink", "tone_type", "tone_value"]

# Scratch channel id — never persisted.
_SCRATCH_CHANNEL = "manual"


def _channel_to_dict(ch: dict) -> dict:
    """Return a tidy channel dict: ordered keys, nulls omitted, floats clean."""
    out = {}
    for key in _CHANNEL_KEY_ORDER:
        val = ch.get(key)
        if val is None:
            continue                       # omit null tone fields
        if isinstance(val, float) and val == int(val):
            val = int(val)                 # 162475500.0 → 162475500
        out[key] = val
    # any extra keys not in the ordered list
    for key, val in ch.items():
        if key not in out and val is not None:
            out[key] = val
    return out


_DONGLE_DEFAULTS = {
    "tune_offset_hz": 0,
    "ppm_correction": 0,
    "direct_sampling": 0,
    "tuner_agc": False,
    "rtl_agc": False,
    "hw_offset_tuning": False,
}


def _dongle_to_dict(d: dict) -> dict:
    """Return a tidy dongle dict: ordered keys, defaults omitted."""
    out = {}
    handled = set()

    for key in _DONGLE_KEY_ORDER:
        handled.add(key)
        if key == "channels":
            channels = [
                _channel_to_dict(ch) for ch in (d.get("channels") or [])
                if ch.get("name") != _SCRATCH_CHANNEL
            ]
            if channels:
                out["channels"] = channels
            continue
        val = d.get(key)
        if val is None:
            continue
        if key in _DONGLE_DEFAULTS and val == _DONGLE_DEFAULTS[key]:
            continue                       # omit value-equals-default noise
        out[key] = val

    # Any truly unknown/custom keys not in the ordered list (rare)
    for key, val in d.items():
        if key in handled or key == "channels" or val is None:
            continue
        if key in _DONGLE_DEFAULTS and val == _DONGLE_DEFAULTS[key]:
            continue
        out[key] = val

    return out


class ConfigManager:
    """Loads and saves configuration (dongles, channels, sinks)."""

    def __init__(self, path: str | None = None):
        if path is None:
            base = os.path.dirname(os.path.dirname(__file__))
            path = os.path.join(base, "config", "config.yaml")

        self.path = path
        self.config = {}
        self.load()

    # ------------------------------------------------------------------
    def load(self):
        """Load YAML config or create default."""
        if not os.path.exists(self.path):
            log.warning("Config file not found: %s. Creating default.", self.path)
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.config = {"dongles": []}
            self.save(self.config)
        else:
            with open(self.path, "r", encoding="utf-8") as f:
                self.config = yaml.safe_load(f) or {"dongles": []}
            log.info("Loaded configuration with %d dongle(s).",
                     len(self.config.get("dongles", [])))

    # ------------------------------------------------------------------
    def save(self, config=None):
        """Save a clean, human-readable YAML config."""
        if config is not None:
            self.config = config

        os.makedirs(os.path.dirname(self.path), exist_ok=True)

        tidy = {
            "dongles": [_dongle_to_dict(d) for d in self.config.get("dongles", [])],
        }
        if "startup" in self.config:
            tidy["startup"] = self.config["startup"]

        with open(self.path, "w", encoding="utf-8") as f:
            yaml.dump(tidy, f,
                      default_flow_style=False,
                      allow_unicode=True,
                      sort_keys=False)          # preserve insertion order
        log.info("Configuration saved to %s", self.path)

    def update_dongle(self, name: str, dongle_cfg: dict):
        """Replace or add a dongle config."""
        dongles = self.config.get("dongles", [])
        updated = False
        for i, d in enumerate(dongles):
            if d.get("name") == name:
                dongles[i] = dongle_cfg
                updated = True
        if not updated:
            dongles.append(dongle_cfg)
        self.save(self.config)

    def remove_dongle(self, name: str):
        """Remove a dongle entry by name."""
        self.config["dongles"] = [
            d for d in self.config.get("dongles", []) if d.get("name") != name
        ]
        self.save(self.config)
