"""Pure-Python audio helpers (no numpy, no audioop: audioop was removed in Python 3.13).

Internal format everywhere: PCM16 little-endian mono at settings.sample_rate (16 kHz).
"""

from __future__ import annotations

import io
import math
import sys
import wave
from array import array

_BIG_ENDIAN = sys.byteorder == "big"


def pcm_to_array(pcm: bytes) -> array:
    a = array("h")
    a.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if _BIG_ENDIAN:
        a.byteswap()
    return a


def array_to_pcm(a: array) -> bytes:
    if _BIG_ENDIAN:
        a = array("h", a)
        a.byteswap()
    return a.tobytes()


def rms(pcm: bytes) -> float:
    a = pcm_to_array(pcm)
    if not a:
        return 0.0
    return math.sqrt(sum(s * s for s in a) / len(a))


def duration_ms(pcm: bytes, sample_rate: int) -> int:
    return int(len(pcm) / 2 * 1000 / sample_rate)


def resample(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Linear-interpolation resampler. Good enough for speech at telephone/STT rates."""
    if src_rate == dst_rate or not pcm:
        return pcm
    src = pcm_to_array(pcm)
    n_out = int(len(src) * dst_rate / src_rate)
    out = array("h", bytes(2 * n_out))
    step = src_rate / dst_rate
    last = len(src) - 1
    for i in range(n_out):
        pos = i * step
        j = int(pos)
        if j >= last:
            out[i] = src[last]
        else:
            frac = pos - j
            out[i] = int(src[j] + (src[j + 1] - src[j]) * frac)
    return array_to_pcm(out)


# --- G.711 mu-law (Twilio media streams) ---------------------------------------------------------

_BIAS = 0x84
_CLIP = 32635


def _linear_to_ulaw(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    if sample < 0:
        sample = -sample
    sample = min(sample, _CLIP) + _BIAS
    exponent = 7
    mask = 0x4000
    while exponent > 0 and not (sample & mask):
        exponent -= 1
        mask >>= 1
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


def _ulaw_to_linear(byte: int) -> int:
    byte = ~byte & 0xFF
    sign = byte & 0x80
    exponent = (byte >> 4) & 0x07
    mantissa = byte & 0x0F
    sample = (((mantissa << 3) + _BIAS) << exponent) - _BIAS
    return -sample if sign else sample


_ULAW_DECODE = [_ulaw_to_linear(b) for b in range(256)]
_ULAW_ENCODE = bytes(_linear_to_ulaw(s - 32768) for s in range(65536))


def ulaw_to_pcm(data: bytes) -> bytes:
    return array_to_pcm(array("h", (_ULAW_DECODE[b] for b in data)))


def pcm_to_ulaw(pcm: bytes) -> bytes:
    enc = _ULAW_ENCODE
    return bytes(enc[s + 32768] for s in pcm_to_array(pcm))


# --- WAV ----------------------------------------------------------------------------------------------


def wav_to_pcm(data: bytes, target_rate: int) -> bytes:
    """Decode a WAV file (PCM16, mono or stereo) to mono PCM16 at target_rate."""
    with wave.open(io.BytesIO(data), "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"unsupported WAV sample width {width}")
    if channels == 2:
        a = pcm_to_array(frames)
        frames = array_to_pcm(array("h", ((a[i] + a[i + 1]) // 2 for i in range(0, len(a) - 1, 2))))
    elif channels != 1:
        raise ValueError(f"unsupported WAV channel count {channels}")
    return resample(frames, rate, target_rate)


def write_stereo_wav(path: str, left: bytes, right: bytes, sample_rate: int) -> None:
    """Left = caller, right = agent. Pads the shorter track with silence."""
    la, ra = pcm_to_array(left), pcm_to_array(right)
    n = max(len(la), len(ra))
    la.extend(array("h", bytes(2 * (n - len(la)))))
    ra.extend(array("h", bytes(2 * (n - len(ra)))))
    stereo = array("h", bytes(4 * n))
    stereo[0::2] = la
    stereo[1::2] = ra
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(array_to_pcm(stereo))


def tone(ms: int, sample_rate: int, freq: float = 440.0, amplitude: int = 3000) -> bytes:
    """Test/mock audio."""
    n = int(sample_rate * ms / 1000)
    return array_to_pcm(array("h", (int(amplitude * math.sin(2 * math.pi * freq * i / sample_rate)) for i in range(n))))
