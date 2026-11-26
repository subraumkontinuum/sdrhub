#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Airband 118-137 MHz AM: scan channels, extract voice snips,
transcribe via ZENTRALE /api/stt -> POST /api/atc. One slot per run."""
import os, sys, math, json, struct, time, subprocess, urllib.request, re

HOME = os.path.expanduser("~")
ENV = {}
for ln in open(os.path.join(HOME, "sdr", "dash.env")):
    m = re.match(r"([A-Z_]+)=(.*)", ln.strip())
    if m:
        ENV[m.group(1)] = m.group(2).strip().strip('"')
BASE = ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr").rsplit("/api/", 1)[0]
TOK = ENV.get("DASH_TOKEN", "")

SR = 2000000.0
GUARD = 121500000
CHANS = [121500000, 119100000, 120300000, 122500000, 118700000,
         127100000, 131825000, 124300000]  # Guard/common channels (25 kHz grid)

import numpy as np

def capture(freq, dur):
    p = "/tmp/atc.cs8"
    r = subprocess.run(["timeout", "-s", "INT", str(dur), "hackrf_transfer",
                        "-f", str(freq), "-s", "2000000", "-w", "2500000",
                        "-b", "8", "-g", "50", "-l", "40", "-a", "0",
                        "-r", p], capture_output=True)
    import time as _t
    if not os.path.exists(p):
        _t.sleep(1)
    if not os.path.exists(p):
        sys.stderr.write((r.stderr or b"").decode(errors="replace")[-300:])
        return None
    raw = np.fromfile(p, dtype=np.int8)
    if len(raw) < 20000:
        return None
    iq = (raw[0::2] + 1j * raw[1::2]).astype(np.float32)
    # 1 MHz -> 8 channels per 1 ms block? NO: 2 Msps, 25-kHz channel -> decimate
    iq = iq[:len(iq) // 400 * 400]
    dec = iq.reshape(-1, 400).mean(axis=1)      # 2 Msps -> 5 kHz
    return np.abs(dec)                          # AM: magnitude ~ envelope

def snips(env, sr_eff):
    """energy-gated voice snips -> [(wav_bytes, start)]"""
    thr = np.percentile(env, 60) + 0.06 * (np.percentile(env, 99) - np.percentile(env, 60))
    on = env > thr
    out = []
    i = 0
    n = len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and (on[j] or (j + 4 < n and on[j:j + 4].any())):
                j += 1
            d = (j - i) / sr_eff
            if 2.0 <= d <= 14.0:
                seg = env[i:j]
                seg = seg - seg.mean()
                pk = max(np.abs(seg).max(), 1e-6)
                pcm = (np.clip(seg / pk, -1, 1) * 30000).astype(np.int16)
                out.append((wav_bytes(pcm.tobytes(), int(sr_eff)), i / sr_eff))
            i = j
        else:
            i += 1
    return out[:2]

def wav_bytes(pcm, rate):
    hdr = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + \
        struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + \
        b"data" + struct.pack("<I", len(pcm))
    return hdr + pcm

def post(path, body, ctype="application/json"):
    req = urllib.request.Request(BASE + path, data=body, method="POST",
                                 headers={"Content-Type": ctype,
                                          "X-Dash-Token": TOK})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=60).read())
    except Exception as e:
        return {"error": str(e)}

def main():
    f = CHANS[int(time.time()) // 15 % len(CHANS)]
    env = capture(f, 12)
    if env is None:
        print("capture failed")
        return
    got = 0
    for wav, st in snips(env, 5000.0):
        r = post("/api/stt", wav, "audio/wav")
        txt = (r.get("text") or "").strip()
        if len(txt) >= 4 and "error" not in r:
            post("/api/atc", {"freq": "%.3f MHz" % (f / 1e6), "text": txt})
            got += 1
            print("snip %.1fs: %s" % (st, txt[:60]))
    print("channel %.3f MHz, snips=%d" % (f / 1e6, got))

main()
