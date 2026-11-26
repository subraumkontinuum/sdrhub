#!/usr/bin/env python3
"""DAB Band III (174-240 MHz): flat-top multiplex detection (band energy/
width only, NO MP2 content decode) -> POST /api/dab."""
import subprocess, json, os, re, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(HERE, "dash.env")):
    if "=" in ln:
        k, v = ln.strip().split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = re.sub(r"/api/sdr$", "", ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr"))
TOK = ENV.get("DASH_TOKEN", "")
BINHZ = 1_000_000
LO, HI = "174", "240"  # this build: MHz
# DAB mux centers (channel 5-13), if a flat-top fits between them
MUXF = [174928000 + 1625000 * i + 350000 for i in range(8)]


def main():
    r = None
    for _ in range(4):
        r = subprocess.run(["hackrf_sweep", "-f", LO + ":" + HI, "-w", str(BINHZ),
                            "-N", "6"],
                           capture_output=True, text=True, timeout=110)
        if "busy" not in r.stderr:
            break
        time.sleep(3)
    rows = []
    for line in r.stdout.splitlines():
        parts = line.strip().split(",")
        if len(parts) < 7:
            continue
        try:
            lo_s = int(parts[2])
            dbms = [float(x) for x in parts[6:]]
        except ValueError:
            continue
        hz = lo_s
        for d in dbms:
            rows.append(d)
            hz += BINHZ
    if not rows:
        print("dab: no sweep data |", (r.stderr.strip().splitlines() or [""])[0][:80])
        return
    nb = len(rows)
    floor = sorted(rows)[nb // 4]
    thr = floor + 18.0
    # contiguous >thr regions >=1.2 MHz wide = mux candidate
    width_min = max(2, int(1_200_000 / BINHZ))
    muxes, run_start = [], None
    for i, v in enumerate(rows + [floor]):
        hot = v > thr
        if hot and run_start is None:
            run_start = i
        elif not hot and run_start is not None:
            w = i - run_start
            if w >= width_min:
                lo_f = (int(LO) + run_start * BINHZ) / 1e6
                hi_f = (int(LO) + i * BINHZ) / 1e6
                ctr = (lo_f + hi_f) / 2
                q = max(rows[run_start:i])
                muxes.append({"f": round(ctr, 3), "q": round(q, 1),
                              "age": 0, "label": "%.1f MHz wide" % (hi_f - lo_f)})
            run_start = None
    muxes = muxes[:12]
    print("dab: %d mux candidates (floor=%.1f)" % (len(muxes), floor))
    for m_ in muxes[:6]:
        print("  ", m_)
    if not TOK:
        return
    body = json.dumps({"muxes": muxes}).encode()
    req = urllib.request.Request(BASE + "/api/dab", data=body,
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    try:
        print(urllib.request.urlopen(req, timeout=10).read()[:80])
    except Exception as e:
        print("post failed:", e)


main()
