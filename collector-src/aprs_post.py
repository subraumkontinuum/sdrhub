#!/usr/bin/env python3
"""APRS leg: record 10 s at 144.800 MHz, FFT-resample (anti-alias!),
decode AFSK1200, post. Amateur-radio APRS only — public and legal."""
import json
import os
import subprocess
import sys
import time
import urllib.request

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aprs_dec import decode  # noqa: E402

D = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(D, "dash.env")):
    if "=" in ln:
        k, v = ln.strip().split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr").rsplit("/api/", 1)[0]
TOK = ENV.get("DASH_TOKEN", "")

FREQ = int(os.environ.get("APRS_FREQ", 144800000))
RF_SR = 2_000_000
AUDIO_SR = 100_000       # target sample rate after resampling
IQ_BW = 30_000           # low-pass width around center frequency


def capture(path, secs=10):
    cmd = ["timeout", "-s", "INT", str(secs), "hackrf_transfer",
           "-r", path, "-f", str(FREQ), "-s", str(RF_SR),
           "-l", "40", "-g", "62", "-a", "0"]
    for _ in range(4):
        rr = subprocess.run(cmd, capture_output=True, text=True)
        if "busy" not in rr.stderr:
            break
        time.sleep(3)
    return os.path.getsize(path) if os.path.exists(path) else 0


def resample(a):
    """Exact FFT resampling 2 MHz -> 100 kHz with low-pass at IQ_BW."""
    BLK = 1_000_000                      # 0.5 s, df = 2 Hz
    nb = len(a) // BLK
    if nb == 0:
        return a, RF_SR
    keep = IQ_BW // 2 + 1                # 15001 bins
    F = np.fft.fft(a[:nb * BLK].reshape(nb, BLK))
    G = np.zeros((nb, AUDIO_SR // 2), dtype=complex)
    G[:, :keep] = F[:, :keep]
    G[:, -(keep - 1):] = F[:, -(keep - 1):]
    out = np.fft.ifft(G, axis=1) * (AUDIO_SR // 2) / BLK
    return out.reshape(-1), AUDIO_SR


def main():
    path = os.path.join(D, "chunk_aprs.cs8")
    n = capture(path)
    if n < 100_000:
        print("aprs: no capture (%d bytes)" % n)
        return 1
    raw = np.fromfile(path, dtype=np.int8)
    os.remove(path)
    a = raw[0::2] + 1j * raw[1::2]
    a, sr = resample(a)
    d = np.angle(a[1:] * np.conj(a[:-1])) * sr / (2.0 * np.pi)
    # audio resampling 100k -> 24k (rate proven by selftest), df=2 Hz grid
    BLK2 = 100_000
    nb2 = len(d) // BLK2
    F2 = np.fft.rfft(d[:nb2 * BLK2].reshape(nb2, BLK2))
    G2 = np.zeros((nb2, 6001), dtype=complex)
    G2[:, :3001] = F2[:, :3001]
    d = np.fft.irfft(G2, n=12000, axis=1).reshape(-1)
    sr = 24000.0
    pk = decode(d, sr)
    print("aprs: %d samples @%d, rms=%.0f Hz, pk90=%.0f, %d packets"
          % (len(d), sr, float(np.std(d)), float(np.percentile(np.abs(d), 90)), len(pk)))
    for p in pk[:5]:
        print("  <%s> %s" % (p["src"], p["text"][:90]))
    if not TOK:
        print("aprs: no token")
        return 1
    body = json.dumps({"pkts": [
        {"text": p["text"][:160], "fr": p["src"][:12], "q": 9999.0, "age": 0}
        for p in pk[:30]]}).encode()
    req = urllib.request.Request(BASE + "/api/aprs", data=body,
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    try:
        print("aprs post:", urllib.request.urlopen(req, timeout=10).read()[:60])
    except Exception as e:
        print("aprs post ERROR:", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
