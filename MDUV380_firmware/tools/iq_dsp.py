#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 yung-megafone
"""I/Q recordings of one DMR (or other narrowband FM) carrier: find the carrier, bring it to 0 Hz at 48 kS/s,
FM-demodulate it. Needs numpy. Used by tyt_ep_capture_check.py; on its own it makes narrowband copies:

    python3 iq_dsp.py narrow WIDE.wav NARROW.wav [--offset-hz HZ]   # 48 kS/s I/Q, the carrier at 0 Hz
    python3 iq_dsp.py fm IQ.wav AUDIO.wav [--offset-hz HZ]          # 48 kHz FM discriminator audio, for dsd-fme

An I/Q WAV is 2 channels of 16-bit signed samples, I left and Q right. A wideband recording must be at a
multiple of 480 kS/s (e.g. 2.4 MS/s); the strongest carrier at least 5 kHz from the centre (clear of the
SDR's DC spike) is taken unless --offset-hz is given. A 48 kS/s recording is taken to be centred on the
carrier already (as `narrow` writes it), unless --offset-hz is given.
"""
import argparse
import sys
import wave

OUT_RATE = 48000


def _np():
    try:
        import numpy
        return numpy
    except ImportError:
        sys.exit("I/Q recordings need numpy (pip install numpy)")


def _lowpass(np, cut, fs, taps):
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cut / fs * n) * np.hamming(taps)
    return (h / h.sum()).astype(np.float32)


def _open(path):
    w = wave.open(path)
    if w.getnchannels() != 2 or w.getsampwidth() != 2:
        sys.exit("%s: not an I/Q recording (need 2 channels of 16-bit samples)" % path)
    fs = w.getframerate()
    if fs != OUT_RATE and fs % (10 * OUT_RATE):
        sys.exit("%s: I/Q sample rate %d is neither 48 kS/s nor a multiple of 480 kS/s" % (path, fs))
    return w, fs


def _chunks(np, w, n):
    while True:
        raw = w.readframes(n)
        if not raw:
            return
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32).reshape(-1, 2)
        yield x[:, 0] + 1j * x[:, 1]


def info(path):
    """-> (sample rate, seconds)."""
    w, fs = _open(path)
    return fs, w.getnframes() / fs


def find_carrier(path):
    """Offset of the strongest ~2 kHz-wide signal from the centre, in Hz (0 for a 48 kS/s recording)."""
    np = _np()
    w, fs = _open(path)
    if fs == OUT_RATE:
        return 0.0
    nfft = 1 << 16
    hold = np.zeros(nfft)
    for z in _chunks(np, w, fs):
        for k in range(0, len(z) - nfft, nfft * 4):
            hold = np.maximum(hold, np.abs(np.fft.fft(z[k:k + nfft] * np.hanning(nfft))) ** 2)
    freqs = np.fft.fftfreq(nfft, 1 / fs)
    hold[np.abs(freqs) < 5000] = 0                              # the DC spike
    smooth = np.convolve(hold, np.ones(64) / 64, mode="same")   # favour a modulated carrier over spurs
    return float(freqs[np.argmax(smooth)])


def baseband(path, offset_hz=None):
    """Yield complex64 blocks at 48 kS/s with the carrier at 0 Hz (±8 kHz channel filter)."""
    np = _np()
    w, fs = _open(path)
    if offset_hz is None:
        offset_hz = find_carrier(path)
    t0 = 0
    if fs == OUT_RATE:
        for z in _chunks(np, w, fs):
            if offset_hz:
                z = z * np.exp(-2j * np.pi * offset_hz * (t0 + np.arange(len(z))) / fs)
                t0 += len(z)
            yield z.astype(np.complex64)
        return
    d1, d2 = 10, fs // 10 // OUT_RATE
    h1, h2 = _lowpass(np, 60e3, fs, 129), _lowpass(np, 8e3, fs / d1, 121)
    tail1, tail2 = np.zeros(len(h1) - 1, complex), np.zeros(len(h2) - 1, complex)
    for z in _chunks(np, w, fs):                                # one second at a time
        z = z * np.exp(-2j * np.pi * offset_hz * (t0 + np.arange(len(z))) / fs)
        t0 += len(z)
        y = np.convolve(np.concatenate([tail1, z]), h1, mode="valid")[::d1]
        tail1 = z[-(len(h1) - 1):]
        y2 = np.convolve(np.concatenate([tail2, y]), h2, mode="valid")[::d2]
        tail2 = y[-(len(h2) - 1):]
        yield y2.astype(np.complex64)


def write_narrow(src, dst, offset_hz=None):
    """Wideband I/Q -> 48 kS/s I/Q WAV with the carrier at 0 Hz. Returns the offset used."""
    np = _np()
    if offset_hz is None:
        offset_hz = find_carrier(src)
    out = wave.open(dst, "wb")
    out.setnchannels(2), out.setsampwidth(2), out.setframerate(OUT_RATE)
    for y in baseband(src, offset_hz):
        iq = np.empty(2 * len(y), dtype=np.float32)
        iq[0::2], iq[1::2] = y.real, y.imag
        out.writeframes(np.clip(np.round(iq), -32768, 32767).astype("<i2").tobytes())
    out.close()
    return offset_hz


def write_fm(src, dst, offset_hz=None):
    """I/Q -> 48 kHz FM discriminator audio (mono 16-bit), the input dsd-fme expects. Returns the offset used."""
    np = _np()
    if offset_hz is None:
        offset_hz = find_carrier(src)
    out = wave.open(dst, "wb")
    out.setnchannels(1), out.setsampwidth(2), out.setframerate(OUT_RATE)
    prev = 1 + 0j
    for y in baseband(src, offset_hz):
        dphi = np.angle(y * np.conj(np.concatenate([[prev], y[:-1]])))
        prev = y[-1]
        out.writeframes(np.clip(dphi * 9000, -32767, 32767).astype("<i2").tobytes())   # ~3 kHz dev -> ~3600
    out.close()
    return offset_hz


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]))
    ap.add_argument("what", choices=("narrow", "fm"))
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--offset-hz", type=float, help="carrier offset from the centre, instead of searching")
    a = ap.parse_args(argv)
    off = (write_narrow if a.what == "narrow" else write_fm)(a.src, a.dst, a.offset_hz)
    print("%s -> %s (carrier at %+.1f kHz from centre)" % (a.src, a.dst, off / 1e3))


if __name__ == "__main__":
    main()
