"""
fm_demod.py
Narrowband FM demodulation with built-in decimation/channel filtering.
"""

import numpy as np


def fm_demodulate(iq: np.ndarray, prev_phase: float = 0.0,
                  sample_rate: int = 2_400_000, audio_rate: int = 48_000,
                  freq_offset_hz: float = 0.0):
    """
    FM demodulate a wideband IQ stream for a single channel at DC (center).

    The IQ stream is first decimated from sample_rate down to audio_rate by
    averaging groups of samples.  This boxcar average acts as a low-pass filter
    with a null at audio_rate/2 (~24 kHz for 48 kHz output), isolating the
    channel sitting at hardware center before the FM discriminator runs.
    Without this step the discriminator sees the instantaneous phase of the
    entire 2.4 MHz wideband composite — which is just noise.

    Args:
        iq:             float32 interleaved I/Q samples normalised to ±1
        prev_phase:     last phase value from previous block (inter-block continuity)
        sample_rate:    input IQ sample rate in Hz  (default 2 400 000)
        audio_rate:     desired output audio rate in Hz (default 48 000)
        freq_offset_hz: Hz to shift the signal before decimation.  Set to
                        (channel_freq - hardware_center) so the desired channel
                        lands at DC for multi-channel blocks.  0 = centre channel.

    Returns:
        audio (np.ndarray float32): demodulated mono audio at audio_rate
        last_phase (float):         last phase angle for next block
    """
    if iq.size < 4:
        return np.zeros(0, np.float32), prev_phase

    # ------------------------------------------------------------------ #
    # 1. Pack interleaved float32 I/Q into complex64
    # ------------------------------------------------------------------ #
    if iq.ndim == 1 and iq.dtype != np.complex64:
        i = iq[::2]
        q = iq[1::2]
        iq_c = (i + 1j * q).astype(np.complex64)
    else:
        iq_c = iq.astype(np.complex64)

    if iq_c.size < 2:
        return np.zeros(0, np.float32), prev_phase

    # ------------------------------------------------------------------ #
    # 2. Digital frequency shift — move the target channel to DC
    #    Multiply by e^(-j2π·offset·n/Fs) to shift by -freq_offset_hz.
    # ------------------------------------------------------------------ #
    if freq_offset_hz != 0.0:
        n = np.arange(len(iq_c), dtype=np.float32)
        shift = np.exp(
            np.complex64(-1j) * np.float32(2.0 * np.pi * freq_offset_hz / sample_rate) * n
        )
        iq_c = iq_c * shift

    # ------------------------------------------------------------------ #
    # 3. Decimate to audio_rate with boxcar (averaging) LPF
    #    Cutoff ≈ audio_rate / 2  (e.g. 24 kHz for 48 kHz output)
    #    This rejects everything outside the centre channel before demod.
    # ------------------------------------------------------------------ #
    decim = max(1, int(round(sample_rate / audio_rate)))
    if decim > 1:
        n = (len(iq_c) // decim) * decim
        if n < decim:
            return np.zeros(0, np.float32), prev_phase
        iq_c = iq_c[:n].reshape(-1, decim).mean(axis=1)

    # ------------------------------------------------------------------ #
    # 4. FM discriminator  (phase difference = instantaneous frequency)
    #    Prepend prev_phase so the unwrap is continuous across blocks.
    # ------------------------------------------------------------------ #
    phase = np.angle(iq_c)
    phase_ext = np.concatenate([[prev_phase], phase])
    dphase = np.diff(np.unwrap(phase_ext))

    # Scale: π rad/sample = maximum deviation → clip to ±1
    audio = np.clip(dphase / np.pi, -1.0, 1.0).astype(np.float32)

    # Remove DC bias left by the discriminator
    audio -= float(audio.mean())

    last_phase = float(phase[-1]) if len(phase) > 0 else prev_phase

    # Narrowband channel power (dBFS) measured on the decimated IQ —
    # used by squelch so it tracks the actual channel, not 2.4 MHz wideband noise.
    nb_rms = float(np.sqrt(np.mean(np.abs(iq_c) ** 2)))
    nb_power_db = 20.0 * np.log10(nb_rms + 1e-12)

    return audio, last_phase, nb_power_db
