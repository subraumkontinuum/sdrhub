#!/usr/bin/env python3
"""GSM-900/DCS-1800 downlinks: carrier band-energy scanning (receive only,
no decoded content) -> POST /api/cells."""
import subprocess, json, os, re, time, statistics, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(HERE, "dash.env")):
    if "=" in ln:
        k, v = ln.strip().split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = re.sub(r"/api/sdr$", "", ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr"))
TOK = ENV.get("DASH_TOKEN", "")
BANDS = [("GSM900", "935:960", 1000000),
         ("DCS1800", "1805:1880", 1000000),
         ("LTE800", "791:806", 1000000)]


def sweep(lo_hi, binhz):
    lo, hi = lo_hi.split(":")
    r = None
    for _ in range(4):
        r = subprocess.run(["hackrf_sweep", "-f", lo + ":" + hi, "-w", str(binhz),
                            "-N", "4"],
                           capture_output=True, text=True, timeout=60)
        if "busy" not in r.stderr:
            break
        time.sleep(3)
    lo_hz = int(float(lo) * 1e6)
    hi_hz = int(float(hi) * 1e6)
    per_pass, nb, lo_s = [], 0, lo_hz
    for ln in r.stdout.splitlines():
        parts = ln.strip().split(",")
        if len(parts) < 7:
            continue
        try:
            dbms = [float(x) for x in parts[6:]]
            nb = int(parts[5])
            lo_s = int(parts[2])
        except ValueError:
            continue
        vals, hz = [], lo_s
        for d in dbms:
            if lo_hz <= hz <= hi_hz:
                vals.append(d)
            hz += binhz
        if vals:
            per_pass.append(vals)
    if not per_pass:
        print("cells sweep stderr:", r.stderr.strip()[:150])
        return None, 0, binhz
    n = min(len(x) for x in per_pass)
    best = [max(p[i] for p in per_pass) for i in range(n)]
    return best, lo_hz / 1e6, binhz


def carriers(vals, lo_mhz, binhz):
    med = statistics.median(vals)
    pk = med + 8
    groups, cur = [], []
    for i, v in enumerate(vals):
        if v > pk:
            cur.append(i)
        else:
            if cur:
                groups.append(cur)
                cur = []
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        mhz = lo_mhz + (g[len(g) // 2] + 0.5) * binhz / 1e6
        peak = max(vals[i] for i in g)
        out.append({"f": round(mhz, 3), "q": round(peak, 1), "age": 0,
                    "bw_khz": len(g) * binhz / 1e3})
    out.sort(key=lambda d: -d["q"])
    return med, out[:40]


def main():
    payload = {"carriers": [], "bands": []}
    for nm, rg, bh in BANDS:
        vals, lo, bh_eff = sweep(rg, bh)
        if not vals:
            print("cells: no sweep data for", nm)
            continue
        med, cs = carriers(vals, lo / 1e6, bh_eff)
        for c in cs:
            c["band"] = nm
        payload["carriers"] += cs
        payload["bands"].append({"band": nm, "q": round(med, 1), "age": 0})
        print("cells:", nm, len(cs), "carriers (noise %.1f)" % med)
    body = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + "/api/cells", data=body,
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    try:
        print(urllib.request.urlopen(req, timeout=10).read().decode()[:80])
    except Exception as e:
        print("post failed:", e)


main()
