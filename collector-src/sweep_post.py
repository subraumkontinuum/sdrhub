#!/usr/bin/env python3
"""hackrf_sweep across several bands -> statistics + FM station list + HW info
-> POST /api/sdrspec."""
import subprocess, json, os, re, time, statistics, urllib.request
import base64
HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(HERE, "dash.env")):
    if "=" in ln:
        k, v = ln.split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = re.sub(r"/api/sdr$", "", ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr"))
TOK = ENV.get("DASH_TOKEN", "")
BANDS = [("FM UKW", "88:108"),
         ("VHF Luft/Marine/AIS", "108:174"),
         ("DAB+ VHF", "174:240"),
         ("TETRA BOS UL", "380:400"),
    ("TETRA BOS DL", "410:430"),
         ("ISM 433 / AM 70cm", "433:438"),
         ("PMR 446", "445:447"),
         ("DVB-T2 / LTE B28", "470:694"),
         ("LTE B20 / GSM-R", "746:960"),
         ("ISM 868", "863:870"),
         ("ADS-B 1090", "1087:1092"),
         ("GNSS / Iridium", "1525:1700"),
         ("LTE B3 / DECT", "1710:1900"),
         ("UMTS / LTE B1", "1920:2200"),
         ("WLAN 2.4G", "2400:2500"),
         ("LTE B7", "2500:2700"),
         ("5G n78 3.6G", "3300:3800"),
         ("WLAN 5.2/5.6G", "5150:5350"),
         ("WLAN 5.8G", "5725:5850")]

def sweep(fr):
    lo_hz, hi_hz = [int(x) * 1_000_000 for x in fr.split(":")]
    r = subprocess.run(["hackrf_sweep", "-w", "100000", "-f", fr, "-N", "1"],
                       capture_output=True, text=True, timeout=90)
    vals = []
    for ln in r.stdout.splitlines():
        parts = ln.strip().split(",")
        if len(parts) < 7:
            continue
        try:
            lo = int(parts[2])
            dbms = [float(x) for x in parts[6:]]
        except ValueError:
            continue
        hz = lo
        for d in dbms:
            if lo_hz <= hz <= hi_hz:  # hackrf_sweep overshoots the band end
                vals.append((hz, d))
            hz += 100000
    return vals

def fm_stations(vals, noise):
    """FM peaks: contiguous bins above noise+10 -> one station per group."""
    groups, run = [], []
    for hz, d in vals:
        mhz = hz / 1e6
        if 86.8 <= mhz <= 109.2 and d > noise + 10:
            run.append((hz, d))
        else:
            if run:
                groups.append(run)
            run = []
    if run:
        groups.append(run)
    out = []
    for grp in groups:
        hz, d = max(grp, key=lambda x: x[1])
        out.append({"mhz": "%.1f" % (hz / 1e6), "dbm": "%.1f" % d})
    return out

def hw_info():
    d = {}
    try:
        r = subprocess.run(["hackrf_info"], capture_output=True, text=True,
                           timeout=25)
        for ln in r.stdout.splitlines():
            if ":" not in ln:
                continue
            k, v = ln.split(":", 1)
            k = k.strip().lower().replace(" ", "_")
            if k in ("serial_number", "hardware_version", "firmware_version",
                     "firmware_part_id"):
                d[k] = v.strip()[:40]
    except Exception:
        pass
    try:
        r = subprocess.run(["systemctl", "show", "sdr-collector",
                            "-p", "SubState",
                            "-p", "ActiveEnterTimestampMonotonic"],
                           capture_output=True, text=True, timeout=10)
        kv = {}
        for x in r.stdout.split():
            if "=" in x:
                a, b = x.split("=", 1)
                kv[a] = b
        if kv.get("SubState"):
            d["collector"] = kv["SubState"]
        ae = kv.get("ActiveEnterTimestampMonotonic", "")
        if ae.isdigit():
            up = int(time.monotonic() * 1e6 - int(ae)) // 1_000_000
            if up >= 86400:
                d["collector_up"] = "%dd %dh" % (up // 86400, up % 86400 // 3600)
            elif up >= 3600:
                d["collector_up"] = "%dh %dmin" % (up // 3600, up % 3600 // 60)
            else:
                d["collector_up"] = "%d min" % (up // 60)
    except Exception:
        pass
    return d

def wf_entry(name, fr, vals):
    """Raw spectrum per band -> <=200 averaged bins, dBm+130 as byte (base64)."""
    dbms = [d for _, d in vals]
    n = len(dbms)
    if n < 8:
        return None
    step = (n + 199) // 200
    cells = []
    for i in range(0, n, step):
        grp = dbms[i:i + step]
        m = sum(grp) / len(grp)
        cells.append(max(0, min(255, int(round(m + 130)))))
    lo, hi = [int(x) for x in fr.split(":")]
    return {"name": name, "lo": lo, "hi": hi, "n": len(cells),
            "d": base64.b64encode(bytes(cells)).decode()}


out, fm = [], []
wfs = []
hw = hw_info()
for name, fr in BANDS:
    try:
        vals = sweep(fr)
    except Exception:
        continue
    if not vals:
        continue
    dbms = [d for _, d in vals]
    noise = statistics.median(dbms)
    peak_hz, peak = max(vals, key=lambda x: x[1])
    occ = 100.0 * sum(1 for d in dbms if d > noise + 6) / len(dbms)
    out.append({"name": name, "range": fr.replace(":", "\u2013") + " MHz",
                "peak_dbm": round(peak, 1), "peak_khz": peak_hz // 1000,
                "noise_dbm": round(noise, 1), "occ": round(occ, 1)})
    w = wf_entry(name, fr, vals)
    if w:
        wfs.append(w)
    if name == "FM UKW":
        fm = fm_stations(vals, noise)
if not out:
    print("sweep: no band data", flush=True)
    raise SystemExit(1)
body = json.dumps({"bands": out, "fm": fm, "hw": hw, "wf": wfs}).encode()
req = urllib.request.Request(BASE + "/api/sdrspec", data=body, method="POST",
                             headers={"Content-Type": "application/json",
                                      "X-Dash-Token": TOK})
print("sdrspec:", urllib.request.urlopen(req, timeout=10).read().decode()[:60],
      "| bands:", len(out), "| fm:", len(fm), "| hw:", len(hw), flush=True)
