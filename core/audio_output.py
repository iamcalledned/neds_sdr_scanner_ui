"""
Handles writing PCM audio to PulseAudio sinks or named pipes.
"""

import os
import shutil
import subprocess
import logging
import numpy as np
import sounddevice as sd

log = logging.getLogger("AudioOutput")

class AudioOutput:
    def __init__(self, output_id: str, sample_rate: int = 48000):
        self.output_id = output_id
        self.sample_rate = sample_rate
        self.stream = None
        self.device_id = None
        self._device_resolved = False
        self._pw_proc = None

    def set_output(self, output_id: str):
        if output_id == self.output_id and self.stream is not None:
            return

        self.close()
        self.output_id = output_id
        self.device_id = None
        self._device_resolved = False

    def _start_pwcat_output(self):
        target = str(self.output_id).strip()
        if not target or target == "default":
            return False

        if shutil.which("pw-cat") is None:
            return False

        try:
            self._pw_proc = subprocess.Popen(
                [
                    "pw-cat",
                    "--playback",
                    "--rate",
                    str(self.sample_rate),
                    "--format",
                    "s16",
                    "--channels",
                    "1",
                    "--target",
                    target,
                    "-",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            log.info("Using pw-cat output target: %s", target)
            return True
        except Exception as e:
            self._pw_proc = None
            log.warning("Failed to start pw-cat for sink %s: %s", target, e)
            return False

    def ensure_output(self):
        if self._device_resolved:
            return

        self._device_resolved = True

        # Preferred path for PipeWire/Pulse named sinks (for recorder monitor capture).
        if self._start_pwcat_output():
            return

        if not self.output_id or self.output_id == "default":
            self.device_id = None
            return

        try:
            devices = sd.query_devices()

            # Preferred path: exact device name match (Pulse sink names like sdr_sink_fd).
            wanted = str(self.output_id).strip()
            for i, d in enumerate(devices):
                name = str(d.get("name", "")).strip()
                if name == wanted and d.get("max_output_channels", 0) > 0:
                    self.device_id = i
                    log.info("Using sounddevice output (exact): %s (id %d)", name, i)
                    return

            # Compatibility fallback for legacy configs that used partial names.
            for i, d in enumerate(devices):
                name = str(d.get("name", ""))
                if wanted and wanted in name and d.get("max_output_channels", 0) > 0:
                    self.device_id = i
                    log.info("Using sounddevice output (fallback): %s (id %d)", name, i)
                    return
        except Exception as e:
            log.warning("Failed to query audio devices for sink %s: %s", self.output_id, e)

        log.warning("Sink %s not found in sounddevice list; using default", self.output_id)
        self.device_id = None

    def write(self, audio):
        if audio.size == 0:
            return
        pcm16 = np.int16(np.clip(audio * 32767.0, -32768, 32767))
        try:
            if self._pw_proc is not None and self._pw_proc.stdin is not None:
                if self._pw_proc.poll() is not None:
                    log.warning("pw-cat output process exited; falling back to local stream.")
                    self._pw_proc = None
                else:
                    self._pw_proc.stdin.write(pcm16.tobytes())
                    self._pw_proc.stdin.flush()
                    return

            if self.stream is None:
                self.ensure_output()

                if self._pw_proc is not None:
                    # ensure_output selected pw-cat path; write handled above next block.
                    self.write(audio)
                    return

                self.stream = sd.OutputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="int16",
                    device=self.device_id,
                    blocksize=1024,
                )
                self.stream.start()
            self.stream.write(pcm16)
        except Exception as e:
            log.error("Audio stream error: %s", e)

    def close(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None

        if self._pw_proc is not None:
            try:
                if self._pw_proc.stdin:
                    self._pw_proc.stdin.close()
            except Exception:
                pass
            try:
                self._pw_proc.terminate()
            except Exception:
                pass
            self._pw_proc = None
