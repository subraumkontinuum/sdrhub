#!/usr/bin/env python3
"""PoCSAG band activity (151.3-153.3 MHz): burst counters and channel occupancy.
Pure band energy — addresses/messages are NOT decoded (TDDDG)."""
import json
import os
import re
import subprocess
import time
import urllib.request

import numpy as np

D = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(D, "dash.env")):
    if "=" in ln:
        k, v = ln.strip().split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = re.sub(r"/api/sdr$", "", ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr"))
TOK = ENV.get("DASH_TOKEN", "")

CENTER = 152300000
RF_SR = 2_000_000
SECS = 20
CHAN = 25_000
W = 512                              # window 256 us, bin 3906.25 Hz
NB = float(RF_SR) / W
# German pager channels — labels only, no content
KNOWN = [(152062500.0, "BOS"), (152262500.0, "SunCall"), (152362500.0, "CityCall"),
         (152562500.0, "Ruf"), (152987500.0, "Alpha")]


def capture(path):
    cmd = ["timeout", "-s", "INT", str(SECS), "hackrf_transfer",
           "-r", path, "-f", str(CENTER), "-s", str(RF_SR),
           "-l", "40", "-g", "40", "-a", "1"]
    for _ in range(4):
        rr = subprocess.run(cmd, capture_output=True, text=True)
        if "busy" not in rr.stderr:
            break
        time.sleep(3)
    return os.path.getsize(path) if os.path.exists(path) else 0


def analyze(path):
    raw = np.fromfile(path, dtype=np.int8)
    a = raw[0::2] + 1j * raw[1::2]
    nb = len(a) // W
    P = np.fft.fftshift(np.abs(np.fft.fft(a[:nb * W].reshape(nb, W))) ** 2, axes=1)
    per = int(round(CHAN / NB))                       # 6 bins ~ 23.4 kHz
    nch = W // per
    ch_e = 10 * np.log10(P[:, :nch * per].reshape(nb, nch, per).sum(axis=2) + 1e-12)
    chans, bursts = [], 0
    band_med = float(np.median(np.median(ch_e, axis=0)))
    for c in range(nch):
        f = CENTER - RF_SR / 2.0 + (c * per + per / 2.0) * NB
        floor = float(np.median(ch_e[:, c]))
        act = ch_e[:, c] > floor + 12
        run = b = 0
        for x in act:
            run = run + 1 if x else 0
            if run == 320:                            # ~82 ms active = 1 burst
                b += 1
        if b or floor > band_med + 6:
            lbl = next((L for (kf, L) in KNOWN if abs(kf - f) < 6000), "")
            chans.append({"f": round(f / 1e6, 4), "q": round(floor, 1), "b": b,
                          "occ": round(100.0 * act.mean(), 1), "lbl": lbl, "age": 0})
            bursts += b
    chans.sort(key=lambda x: -(x["b"] * 100 + x["occ"]))
    return chans[:12], bursts


def main():
    path = os.path.join(D, "chunk_pager.cs8")
    n = capture(path)
    if n < 500_000:
        print("pager: no capture (%d bytes)" % n)
        return 1
    chans, bursts = analyze(path)
    os.remove(path)
    print("pager: %d channels, %d bursts" % (len(chans), bursts))
    for c in chans[:6]:
        print("  %.4f MHz floor=%.1f b=%d occ=%.1f%% %s"
              % (c["f"], c["q"], c["b"], c["occ"], c["lbl"]))
    if not TOK:
        print("pager: no token")
        return 1
    body = json.dumps({"chans": chans, "bursts": bursts}).encode()
    req = urllib.request.Request(BASE + "/api/pocsag", data=body,
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    try:
        print("pager post:", urllib.request.urlopen(req, timeout=10).read()[:60])
    except Exception as e:
        print("pager post error:", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
