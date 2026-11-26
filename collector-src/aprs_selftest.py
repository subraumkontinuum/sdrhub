#!/usr/bin/env python3
"""Generate a synthetic APRS AFSK1200 signal and run it through multimon-ng.
Proves the decoder chain + provides the output format for aprs_leg.py."""
import struct, subprocess, sys, wave, math

def crc_ccitt(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return (~crc) & 0xFFFF

def ax25_ui(info, src="DB0TST-9", dst="APRS,TCPIP*"):
    def addr(a):
        s = (a[:6].upper() + " " * 6)[:6]
        b = [((ord(c) << 1) & 0xFF) for c in s]
        ssid = 0x60 if "-" not in a else 0x60 | (int(a.split("-")[1]) << 1)
        b.append(ssid)
        b[-1] &= 0xFE
        return bytes(b)
    dst_a = b"".join(addr(x) for x in dst.split(","))
    src_a = addr(src); src_a = src_a[:-1] + bytes([src_a[-1] | 1])
    ctrl = bytes([0x03, 0xF0])  # UI, no pid extension... pid
    pid = bytes([0xF0])
    body = dst_a + src_a + ctrl + pid + info.encode()
    c = crc_ccitt(body)
    return body + bytes([c & 0xFF, c >> 8])

def bits_to_wave(frame, sr=8000, baud=1200.0):
    bits = []
    flag = 0x7E
    for _ in range(40):
        bits += [(flag >> i) & 1 for i in range(8)]  # 7 ones (NRZI toggle)
    by = bytearray()
    for b in range(7):
        by.append(flag)
    frame_bits = []
    def put_bits(byte):
        frame_bits.extend([(byte >> i) & 1 for i in range(8)])  # LSB first
    for b in frame:
        put_bits(b)
    # bit stuffing: five 1s -> insert 0
    out, ones = [], 0
    for bit in frame_bits:
        out.append(bit); ones = ones + 1 if bit else 0
        if ones == 5:
            out.append(0); ones = 0
    bits += out
    for _ in range(20):
        bits += [(flag >> i) & 1 for i in range(8)]
    # NRZI -> tone
    srt = sr / baud
    tone, phase, mark = 0, 0.0, True  # mark=1 -> 1200 Hz
    wave_smp = []
    for bit in bits:
        if bit:
            mark = not mark
        f = 1200.0 if mark else 2200.0
        for _ in range(int(round(srt))):
            phase += 2 * math.pi * f / sr
            wave_smp.append(int(15000 * math.sin(phase)))
    return wave_smp

info = "Test from ZENTRALE APRS chain >APZENT"
frame = ax25_ui(info)
smp = bits_to_wave(frame)
with wave.open("/tmp/aprs_test.wav", "w") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
    w.writeframes(b"".join(struct.pack("<h", s) for s in smp))
print("wav written, decoder test:")
r = subprocess.run(["multimon-ng", "-t", "wav", "AFSK1200", "/tmp/aprs_test.wav"],
                   capture_output=True, text=True, timeout=60)
print("STDOUT:", repr(r.stdout[:800]))
print("STDERR:", r.stderr[:300])
