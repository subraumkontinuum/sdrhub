#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic AIS frame (GMSK h=0.5) -> the complete demod chain must return the MMSI."""
import numpy as np, math, sys
sys.path.insert(0, "/home/kali/sdr")
from scipy.signal import lfilter, firwin
import pyais
from ais_post import phase_deltas, find_frames, payload_ascii, crc16, bitstream_for_phase

SENT = "!AIVDM,1,1,,A,B398u1PP00Gd?E8T8RhK@7wl0000,0*22"
pl = SENT.split(",")[5]
bits = "".join(format((lambda v: v - 8 if v > 87 else v)(ord(c)) - 48, "b").zfill(6) for c in pl)
frame = "011111100100100010101111" + bits          # 192
crc = crc16([int(x) for x in frame])
frame += "".join(format((crc >> (15 - i)) & 1, "b") for i in range(16))

SR, sps = 76800, 8
N = (len(frame) + 40) * sps
freq = np.zeros(N)
lvl = -1.0
for i, b in enumerate(frame):
    if b == "1":
        lvl = -lvl
    a = i * sps
    freq[a:a + sps] += 2400 * lvl                  # GMSK excursion, h=0.5
sig = np.exp(1j * np.cumsum(freq) * 2 * math.pi / SR)
rng = np.random.default_rng(7)
rx = sig * np.exp(2j * math.pi * 900 * np.arange(N) / SR)
rx += rng.normal(0, .12, N) + 1j * rng.normal(0, .12, N)

d = phase_deltas(rx)
hits = 0
for p in range(8):
    st = bitstream_for_phase(d, p)
    for f in find_frames(st):
        asc = payload_ascii(f)
        body = "AIVDM,1,1,,A," + asc + ",0"
        cks = 0
        for ch in body:
            cks ^= ord(ch)
        try:
            ms = list(pyais.decode("!" + body + "*%02X" % cks))
            m = ms[0] if ms else None; mm = getattr(m, "mmsi", None)
        except Exception as e:
            mm = "decode:%s" % e
        hits += 1
        print("Frame p=%d" % p, asc[:34], "mmsi:", mm)
print("hits:", hits)
