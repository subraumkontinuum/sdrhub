#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import numpy as np, math, sys
sys.path.insert(0, "/home/kali/sdr")
from scipy.signal import lfilter, firwin
import pyais
from ais_post import crc16, bits_to_int, payload_ascii, find_frames, PRE

SENT = "!AIVDM,1,1,,A,B398u1PP00Gd?E8T8RhK@7wl0000,0*22"
pl = SENT.split(",")[5]
bits = "".join(format((lambda v: v - 8 if v > 87 else v)(ord(c)) - 48, "b").zfill(6) for c in pl)
frame = "011111100100100010101111" + bits
crc = crc16([int(x) for x in frame])
frame += "".join(format((crc >> (15 - i)) & 1, "b") for i in range(16))
lvl, cur = [], 0
for b in frame:
    if b == "1":
        cur ^= 1
    lvl.append(cur)

SR, sps = 76800, 8
N = (len(lvl) + 40) * sps
freq = np.zeros(N)
for i, L in enumerate(lvl):
    a, b2 = i * sps, (i + 1) * sps
    # FM0: level change -> frequency excursion over half a bit (+/-)
    prev = lvl[i - 1] if i else lvl[0]
    if L != prev:
        freq[a + 2:a + 6] += 4800
        freq[a + 6:a + 10] -= 4800
sm = firwin(33, 9600, window=("gaussian", 1.5), fs=SR)
freq = lfilter(sm, [1.0], freq)
sig = np.exp(1j * np.cumsum(freq) * 2 * math.pi / SR)
rng = np.random.default_rng(7)
rx = sig * np.exp(2j * math.pi * 900 * np.arange(N) / SR)
rx += rng.normal(0, .12, N) + 1j * rng.normal(0, .12, N)

lp = firwin(161, 12000, window="hamming", fs=SR)
xf = lfilter(lp, [1.0], rx)
d = np.angle(xf[1:] * np.conj(xf[:-1]))
print("|d| percentiles:", np.round(np.percentile(np.abs(d), [50, 85, 99, 99.9, 100]), 3))
thr = np.percentile(np.abs(d), 99.5) * 0.5
up = np.bitwise_xor.accumulate((d > thr).astype(np.int8))
dn = np.bitwise_xor.accumulate((d < -thr).astype(np.int8))
best = 0
for name, v in (("up", up), ("dn", dn), ("u~", 1 - up), ("d~", 1 - dn)):
    for p in range(8):
        s = v[p::8]
        data = s[:-1] ^ s[1:]
        sc = np.zeros(len(data) - 24, dtype=np.int16)
        dd = data.astype(np.int16)
        for i, q in enumerate(PRE):
            sc += (dd[i:i + len(data) - 24] == q)
        if sc.max() > best:
            best = sc.max()
            if sc.max() >= 20:
                print(name, p, "score", sc.max(), "pos", sc.argmax())
print("best preamble score:", best, "/24")
print("expected level sequence[:24]:", lvl[:24])
