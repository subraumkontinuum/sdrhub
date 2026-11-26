#!/usr/bin/env python3
"""TETRA BOS downlink 410-430 MHz: finds active base stations.
Receive-only: carrier + TDMA wobble (70.6 Hz frame rate), no content."""
import json, os, re, subprocess, sys, urllib.request
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
try:
    for ln in open(os.path.join(HERE, "dash.env")):
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            k, v = ln.split("=", 1)
            ENV[k.strip()] = v.strip()
except FileNotFoundError:
    pass
BASE = re.sub(r"/api/sdr$", "", ENV.get("DASH_URL",
               "http://127.0.0.1:8098/api/sdr"))
TOK = ENV.get("DASH_TOKEN", "")
LO_M, HI_M = 410, 430
SR = 2_000_000
FRAME_HZ = 70.588


def carrier_candidates():
    try:
        r = subprocess.run(["hackrf_sweep", "-w", "25000",
                            "-f", f"{LO_M}:{HI_M}", "-N", "1"],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return []
    pts = []
    for ln in r.stdout.splitlines():
        parts = ln.strip().split(",")
        if len(parts) < 7:
            continue
        try:
            khz = int(parts[2]) // 1000
            dbms = [float(x) for x in parts[6:]]
        except ValueError:
            continue
        for d in dbms:
            if LO_M * 1000 <= khz <= HI_M * 1000:
                pts.append((khz, d))
            khz += 25
    if not pts:
        return []
    sv = sorted(d for _, d in pts)
    noise = sv[len(sv) // 2]
    grps, grp = [], []
    for khz, d in pts:
        if d > noise + 12:
            if grp and khz - grp[-1][0] > 125:
                grps.append(grp)
                grp = []
            grp.append((khz, d))
        elif grp:
            grps.append(grp)
            grp = []
    if grp:
        grps.append(grp)
    tops = []
    for g in grps:
        peak = max(g, key=lambda x: x[1])
        tops.append((peak[0] + (len(g) - 1) * 12, peak[1]))  # band center
    tops.sort(key=lambda x: -x[1])
    return tops[:6]


def capture(center_mhz):
    fn = "/tmp/tetra_iq.cs8"
    try:
        os.remove(fn)
    except OSError:
        pass
    subprocess.run(f"timeout -s INT 1.6 hackrf_transfer -r {fn} "
                   f"-f {int(center_mhz * 1e6)} -s {SR} -l 40 -g 62 -a 0",
                   shell=True, capture_output=True, timeout=15)
    try:
        raw = np.fromfile(fn, dtype=np.int8)
    except (FileNotFoundError, OSError):
        return None
    n = (len(raw) // 2) * 2
    if n < SR:
        return None
    iq = (raw[:n:2].astype(np.float32)
          + 1j * raw[1:n:2].astype(np.float32))
    return iq - iq.mean()


def tdma_score(iq, cand_mhz, center_mhz):
    off = (cand_mhz - center_mhz) * 1e6
    t = np.arange(len(iq)) / SR
    x = iq * np.exp(-2j * np.pi * off * t)
    k = SR // 25000
    env = np.abs(np.convolve(x, np.ones(k) / k,
                             mode="valid")).astype(np.float64)
    env = env[:int(1.5 * 25000)]
    if len(env) < 24000:
        return 0.0
    e = env - env.mean()
    F = np.abs(np.fft.rfft(np.hanning(len(e)) * e))
    fr = np.fft.rfftfreq(len(e), 1.0 / 25000)
    band = (fr > 5) & (fr < 400)
    floor = np.median(F[band])
    if floor <= 0:
        return 0.0
    best = 0.0
    fam = []
    for h in (1, 2):
        c = FRAME_HZ * h
        m = (fr > c - 2.5) & (fr < c + 2.5)
        if m.any():
            fam.append(float(F[m].max() / floor))
    if len(fam) == 2 and min(fam) >= 3.0:
        best = sum(fam) / 2
    elif fam and fam[0] >= 8.0:
        best = fam[0]
    return best


def main():
    cands = carrier_candidates()
    stations = []
    for khz, dbm in cands:
        cand = khz / 1e6
        center = round(cand - 0.4, 3)          # 400 kHz offset tuning: no DC image
        iq = capture(center)
        if iq is None:
            continue
        sc = tdma_score(iq, cand, center)
        print(f"{cand:.3f} MHz  {dbm:+.1f} dBm  tdma {sc:.1f}",
              file=sys.stderr)
        if sc >= 4.0:
            stations.append({"mhz": f"{cand:.3f}", "dbm": f"{dbm:.1f}",
                             "score": f"{sc:.0f}"})
    payload = {"stations": stations, "carriers": len(cands)}
    req = urllib.request.Request(BASE + "/api/tetrast",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print("tetrast POST:", r.read().decode()[:120])
    except Exception as e:
        print("tetrast POST failed:", str(e)[:120])


if __name__ == "__main__":
    main()
