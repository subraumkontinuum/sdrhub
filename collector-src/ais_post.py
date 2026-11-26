#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIS 161.975/162.025 MHz: HackRF-cs8 -> GMSK/NRZI -> AIVDM -> pyais -> POST."""
import os, sys, json, math, time, subprocess, urllib.request
import numpy as np
from scipy.signal import resample_poly, firwin, lfilter

HERE = os.path.dirname(os.path.abspath(__file__))
DASH = os.environ.get("DASH_URL", "")
TOK = os.environ.get("DASH_TOKEN", "")
FREQ, RATE = 162000000, 2000000
SR = 76800  # 8 samples/symbol at 9600 bps
PRE = np.array([0, 1, 1, 1, 1, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 0,
                1, 0, 1, 0, 1, 1, 1, 1], dtype=np.int8)

def capture(dur=25):
    out = "/tmp/ais.cs8"
    if os.path.exists(out):
        os.remove(out)
    r = subprocess.run(["timeout", "-s", "INT", str(dur), "hackrf_transfer",
                        "-f", str(FREQ), "-s", str(RATE),
                        "-g", "50", "-l", "42", "-a", "1", "-r", out],
                       capture_output=True, text=True)
    return out if os.path.exists(out) else None

def phase_deltas(x):
    """Phase difference per sample (frequency)."""
    lp = firwin(201, 6000, window="hamming", fs=SR)
    x = lfilter(lp, [1.0], x)
    return np.angle(x[1:] * np.conj(x[:-1]))

def bitstream_for_phase(d, p):
    """GMSK: soft level per full bit slot, then NRZI recovery."""
    s = d[p:]
    nbits = len(s) // 8
    if nbits < 30:
        return np.zeros(0, dtype=np.int8)
    i = np.arange(nbits) * 8
    c = np.concatenate(([0.0], np.cumsum(s)))
    lvl = c[i + 8] - c[i]                        # integral over bit slot
    pos = lvl > 0                                # soft level slicing
    return np.bitwise_xor(pos[1:], pos[:-1]).astype(np.int8)

def find_frames(bits):
    """Find 24-bit preambles (<=1 error); CRC over sync+payload (192)."""
    n = len(bits)
    if n < 240:
        return []
    b = bits.astype(np.int64)
    score = np.zeros(n - 24, dtype=np.int16)
    for i, v in enumerate(PRE):
        score += (b[i:i + n - 24] == v)
    frames = []
    for e in np.where(score >= 23)[0]:
        for slip in (0, -1, 1):
            s = e + slip
            if s < 0 or s + 208 > n:
                continue
            cov = b[s:s + 208]                       # sync+data+FCS
            if (len(cov) == 208 and
                    crc16(cov[:192]) == bits_to_int(cov[192:208])):
                frames.append(cov[24:192])
                break
    return frames

def crc16(bitsv):
    crc = 0xFFFF
    for bit in list(bitsv):
        top = (crc ^ (bit << 15)) & 0xFFFF
        crc = ((crc << 1) & 0xFFFF) ^ (0x1021 if top & 0x8000 else 0)
    return crc

def bits_to_int(bitsv):
    v = 0
    for b in list(bitsv):
        v = (v << 1) | int(b)
    return v

def payload_ascii(bitsv):
    out = []
    for i in range(0, 168, 6):
        v = bits_to_int(bitsv[i:i + 6])
        c = v + 48
        if v >= 40:
            c += 8
        out.append(chr(c))
    return "".join(out)

def decode_all(path):
    raw = np.fromfile(path, dtype=np.int8)
    iq = raw[: len(raw) // 2 * 2].astype(np.float32)
    iq = (iq[0::2] + 1j * iq[1::2])
    ships = {}
    nmsg = 0
    for ch in (161975000, 162025000):
        off = ch - FREQ
        # coarse frequency scan (HackRF without TCXO: up to ~3 kHz offset)
        for ftry in (0, 3000, -3000, 1500, -1500, 4500, -4500):
            n = np.arange(len(iq))
            mix = iq * np.exp(-2j * math.pi * (off + ftry) * n / RATE)
            dsamp = resample_poly(mix, SR, RATE)
            d = phase_deltas(dsamp)
            got = False
            for p in range(8):
                stream = bitstream_for_phase(d, p)
                for f in find_frames(stream):
                        nmsg += 1
                        got = True
                        try:
                            sent = "!AIVDM,1,1,,A," + payload_ascii(f) + ",0"
                            body = sent[1:sent.index("*")] if "*" in sent else sent[1:]
                            cs = 0
                            for c in body:
                                cs ^= ord(c)
                            msg = pyais_decode(sent + "*%02X" % cs)
                            if msg is None:
                                continue
                            mmsi = str(getattr(msg, "mmsi", "") or "")
                            if not mmsi or mmsi == "0":
                                continue
                            rec = ships.setdefault(mmsi, {"mmsi": mmsi})
                            for a, k in (("lat", "lat"), ("lon", "lon"),
                                         ("sog", "sog"), ("cog", "cog"),
                                         ("hdg", "hdg")):
                                v = getattr(msg, a, None)
                                if v is not None:
                                    rec[k] = str(round(float(v), 4))
                            nm = getattr(msg, "name", None) or getattr(msg, "shipname", None)
                            if nm and str(nm).strip(" @"):
                                rec["name"] = str(nm).strip(" @")[:20]
                        except Exception:
                            pass
                #Preamble hits per variant are counted via nmsg
            if got:
                break  # frequency fits
    return ships, nmsg

def pyais_decode(sent):
    try:
        import pyais
        r = pyais.decode(sent)
        if hasattr(r, "__iter__") and not hasattr(r, "mmsi"):
            r = next(iter(r), None)
        return r
    except Exception:
        return None

def post(ships):
    if not DASH:
        return "no DASH_URL"
    body = json.dumps({"ships": list(ships.values())[:30], "n": len(ships)}).encode()
    req = urllib.request.Request(DASH.rstrip("/") + "/api/ais", data=body,
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    return urllib.request.urlopen(req, timeout=15).read()[:60]

if __name__ == "__main__":
    dur = int(sys.argv[1]) if len(sys.argv) > 1 else 25
    p = capture(dur)
    if not p:
        print("capture failed")
        sys.exit(1)
    ships, n = decode_all(p)
    print("msgs:", n, "ships:", len(ships))
    for s in list(ships.values())[:6]:
        print(" ", s.get("mmsi"), s.get("name", "?"), s.get("lat"), s.get("lon"))
    if ships:
        print("post:", post(ships))
