#!/usr/bin/env python3
"""AFSK1200/AX.25 decoder (pure numpy) — basis for the APRS leg (145.825 ISS APRS etc.).

Input: discriminator baseband (audio frequency in Hz, from IQ discrimination), sr (Hz).
Output: list of parsed APRS packets. Receive-only amateur-radio APRS (public, legal)."""
import os
import sys
import numpy as np


def crc_ccitt(data):
    """Reflected CRC-CCITT (poly 0x8408, init 0xFFFF, xorout 0xFFFF) — AX.25."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def _parse_frame(frame):
    """AX.25 UI: dst(7) src(7) ctrl pid info fcs(2)."""
    if len(frame) < 16:
        return None
    c = crc_ccitt(frame[:-2])
    if frame[-2] != (c & 0xFF) or frame[-1] != ((c >> 8) & 0xFF):
        return None
    if (frame[6] & 1) or not (frame[13] & 1):
        return None
    if frame[14] != 0x03:
        return None
    pid = frame[15]
    if pid == 0xF0:
        info = frame[16:-2]
    elif pid == 0xCC and len(frame) > 18:
        info = frame[17:-2]
    else:
        return None

    def addr(o):
        s = "".join(chr((frame[o + i] >> 1) & 0x7F) for i in range(6)).strip()
        ssid = (frame[o + 6] >> 1) & 0x0F
        return f"{s}-{ssid}" if ssid else s

    try:
        text = info.decode("latin-1").strip()
    except Exception:
        return None
    if not text:
        return None
    return {"src": addr(7), "dst": addr(0), "text": text}


def decode(audio, sr, station_hint=""):
    x = np.convolve(np.asarray(audio, dtype=np.float64), np.ones(3) / 3.0, "same")
    if x.std() < 1e-9:
        return []
    x = np.abs(x)
    lo, hi = np.percentile(x, 10), np.percentile(x, 90)
    thr = 0.5 * (lo + hi) if hi - lo > 300 else 1700.0
    sps = sr / 1200.0
    lev0 = x > thr
    tr = np.flatnonzero(np.diff(lev0.astype(np.int8)) != 0)
    if len(tr) < 40:
        return []
    n = len(x)
    # clock recovery via spectral line at the baud rate in the transition edges
    e = np.zeros(n)
    e[tr[tr < n]] = 1.0
    E = np.fft.rfft(e)
    kb = max(1, int(round(n / sps)))
    ph0 = (-np.angle(E[kb]) * n / (2 * np.pi * kb)) % sps

    out, seen = [], set()

    FLAG = (0, 1, 1, 1, 1, 1, 1, 0)

    def harvest(lev):
        bits = [1 if lev[k] != lev[k - 1] else 0 for k in range(1, len(lev))]
        if os.environ.get("APRS_DEBUG"):
            print("dbg bits64:", "".join(map(str, bits[:64])), "flags:", _count_flags(bits))
        # find flag pattern in the RAW NRZI bit stream (before unstuffing!)
        pos = []
        i = 0
        while True:
            j = _find_flag(bits, i)
            if j < 0:
                break
            pos.append(j)
            i = j + 8
        for a, b2 in zip(pos, pos[1:]):
            seg = bits[a + 8:b2]
            if len(seg) < 128:   # 16 bytes minimum
                continue
            us, ones = [], 0
            for bb in seg:
                if ones == 5 and bb == 0:
                    ones = 0
                    continue          # remove the encoder's stuffing 0
                us.append(bb)
                ones = ones + 1 if bb else 0
            for boff in range(8):
                by = bytearray()
                for k in range(boff, len(us) - 7, 8):
                    v = 0
                    for t in range(8):
                        v |= us[k + t] << t
                    by.append(v)
                if os.environ.get("APRS_DEBUG"):
                    print(f"dbg seg boff={boff} by={bytes(by).hex() + ' len=' + str(len(by))} parse={_parse_frame(by)}")
                p = _parse_frame(by)
                if p and p["text"] not in seen:
                    seen.add(p["text"])
                    out.append(p)

    def _count_flags(bits):
        c, i, n = 0, 0, len(bits)
        while i + 8 <= n:
            if bits[i] == 0 and bits[i + 7] == 0 and all(bits[i + t] for t in range(1, 7)):
                c += 1
                i += 8
            else:
                i += 1
        return c

    def _find_flag(bits, start):
        i = start
        n = len(bits)
        while i + 8 <= n:
            if bits[i] == 0 and bits[i + 7] == 0 and all(bits[i + t] for t in range(1, 7)):
                return i
            i += 1
        return -1

    for kk in range(8):
        ph = ph0 + kk * sps / 8.0
        lev = [1 if x[int(ph + k * sps + sps / 2)] > thr else 0
               for k in range(int((n - ph - sps) / sps))]
        harvest(lev)
        if out:
            break
    if os.environ.get("APRS_DEBUG"):
        print(f"dbg: n={n} thr={thr:.0f} kb={kb} ph0={ph0:.2f} tr={len(tr)} res={len(out)}")
    return out


def _selftest():
    def ax25_ui(dst, src, info):
        def addr(a):
            s = (a[:6].upper() + "      ")[:6]
            b = bytes((ord(ch) << 1) & 0xFF for ch in s)
            ssid = (int(a.split("-")[1]) << 1) if "-" in a else 0
            return b + bytes([0x60 | ssid])
        d = addr(dst)                                   # dst reference bit = 0
        s = addr(src)[:-1] + bytes([addr(src)[-1] | 1])  # src reference bit = 1
        body = d + s + bytes([0x03, 0xF0]) + info.encode("latin-1")
        c = crc_ccitt(body)
        return body + bytes([c & 0xFF, (c >> 8) & 0xFF])

    sr, sps = 24000.0, 20.0

    def bits_of(byte):
        return [(byte >> i) & 1 for i in range(8)]

    frame = ax25_ui("APRS", "DB0TST-9", "Test from ZENTRALE >APRS")
    payload = []
    for b in frame:
        payload.extend(bits_of(b))
    stuf, ones = [], 0
    for b in payload:
        stuf.append(b)
        ones = ones + 1 if b else 0
        if ones == 5:
            stuf.append(0)
            ones = 0
    bits = []
    for _ in range(50):
        bits.extend(bits_of(0x7E))
    bits.extend(stuf)
    for _ in range(30):
        bits.extend(bits_of(0x7E))

    lvl, lvls = 0, []
    for b in bits:
        if b:
            lvl ^= 1
        lvls.append(lvl)

    ph, iq = 0.0, []
    for L in lvls:
        f = 1200.0 if L == 0 else 2200.0
        for _ in range(int(round(sps))):
            ph += 2 * np.pi * f / sr
            iq.append(complex(np.cos(ph), np.sin(ph)))
    a = np.array(iq, dtype=np.complex128)
    disc = np.angle(a[1:] * np.conj(a[:-1])) * sr / (2 * np.pi)
    res = decode(disc, sr)
    print("SELFTEST:", res)
    return any(r["src"].startswith("DB0TST") for r in res)


if __name__ == "__main__":
    ok = _selftest()
    print("SELFTEST", "OK" if ok else "FAIL")
    sys.exit(0 if ok else 1)
