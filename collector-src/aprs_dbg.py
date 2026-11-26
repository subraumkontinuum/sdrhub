import numpy as np
import aprs_dec as A

sr, sps = 24000.0, 20.0

def bits_of(b):
    return [(b >> i) & 1 for i in range(8)]

# Build frame
def addr(a):
    s = (a[:6].upper() + "      ")[:6]
    bb = bytes((ord(ch) << 1) & 0xFF for ch in s)
    ssid = (int(a.split("-")[1]) << 1) if "-" in a else 0
    return bb + bytes([0x60 | ssid])

d = addr("APRS")
s7 = addr("DB0TST-9")
s7 = s7[:-1] + bytes([s7[-1] | 1])
body = d + s7 + bytes([0x03, 0xF0]) + b"Test from ZENTRALE >APRS"
c = A.crc_ccitt(body)
frame = body + bytes([c & 0xFF, (c >> 8) & 0xFF])
print("frame hex:", frame[:16].hex(), "len", len(frame))
print("crc-check:", A._parse_frame(frame))

# direct bit level: stuffing + flags + NRZI levels, harvest without sampling
payload = []
for b in frame:
    payload.extend(bits_of(b))
stuf, ones = [], 0
for b in payload:
    stuf.append(b)
    ones = ones + 1 if b else 0
    if ones == 5:
        stuf.append(0); ones = 0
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

# recreate decode() internals: harvest on lvls directly
import types
x = np.array(lvls, dtype=np.float64)  # levels directly
# reproduce harvest locally
us, ones = [], 0
for k in range(1, len(lvls)):
    b = 1 if lvls[k] != lvls[k - 1] else 0
    us.append(b)
    ones = ones + 1 if b else 0
    if ones == 5:
        us.append(0); ones = 0
by = bytearray()
for k in range(0, len(us) - 7, 8):
    v = 0
    for i in range(8):
        v |= us[k + i] << i
    by.append(v)
print("by[:24]:", bytes(by[:24]).hex())
print("7e7e at:", by.find(b"\x7e\x7e"))
