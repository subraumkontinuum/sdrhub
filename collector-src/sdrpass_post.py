#!/usr/bin/env python3
"""NOAA-APT pass prediction (next 48h) -> POST /api/sdrpass.
Pure sgp4: ECEF vector math, no ephemeris file needed."""
import json, math, os, sys, urllib.request
import datetime as dt
from sgp4.api import Satrec, WGS72, jday

def gstime(jdut1):
    # IAU 1982 GMST in radians (matches the original sgp4 formula)
    d = jdut1 - 2451545.0
    return math.radians((280.46061837 + 360.98564736629 * d) % 360.0)

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(HERE, "dash.env")):
    if "=" in ln:
        k, v = ln.split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr").rsplit("/api/", 1)[0]
TOK = ENV.get("DASH_TOKEN", "")
LAT, LON, ALT = 52.52, 13.40, 35.0   # Berlin fallback; ~/sdr/location.txt overrides
try:
    p = open(os.path.join(HERE, "location.txt")).read().split(",")
    LAT, LON, ALT = float(p[0]), float(p[1]), float(p[2])
except Exception:
    pass
WANT = {"NOAA 19": "137.100 APT", "METEOR-M2 3": "137.100 APT",
        "METEOR-M2 4": "137.900 LRPT", "METEOR-M 2": "137.900 QPSK"}

def fetch_tle():
    txt = urllib.request.urlopen(
        "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=tle",
        timeout=30).read().decode()
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    sats = {}
    for i in range(0, len(lines) - 2, 3):
        if lines[i] in WANT:
            sats[lines[i]] = (lines[i + 1], lines[i + 2])
    return sats

A_E, A_F = 6378.137, 1 / 298.257223563
E2 = A_F * (2 - A_F)

def ecef(lat, lon, h):
    la, lo = math.radians(lat), math.radians(lon)
    n = A_E / math.sqrt(1 - E2 * math.sin(la) ** 2)
    return ((n + h) * math.cos(la) * math.cos(lo),
            (n + h) * math.cos(la) * math.sin(lo),
            (n * (1 - E2) + h) * math.sin(la))

def el_of(sat, jd, fr, obs, up):
    gmst = gstime(jd + fr)
    err, pos, _ = sat.sgp4(jd, fr)
    if err:
        return -90
    c, s = math.cos(gmst), math.sin(gmst)
    x = c * pos[0] + s * pos[1] - obs[0]
    y = -s * pos[0] + c * pos[1] - obs[1]
    z = pos[2] - obs[2]
    r = math.sqrt(x * x + y * y + z * z)
    if r < 1:
        return -90
    return math.degrees(math.asin((x * up[0] + y * up[1] + z * up[2]) / r))

def main():
    sats = {}
    for name, (l1, l2) in fetch_tle().items():
        sats[name] = Satrec.twoline2rv(l1, l2, WGS72)
    obs = ecef(LAT, LON, ALT / 1000.0)
    la, lo = math.radians(LAT), math.radians(LON)
    up = (math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la))
    now = dt.datetime.now(dt.timezone.utc)
    passes = []
    for name, sat in sats.items():
        cur = None
        best = (0, 0)
        for step in range(0, 48 * 120):  # 48h in 30s steps
            t = now + dt.timedelta(seconds=step * 30)
            jd, fr = jday(t.year, t.month, t.day, t.hour, t.minute,
                          t.second + t.microsecond / 1e6)
            el = el_of(sat, jd, fr, obs, up)
            if el > 10:
                if cur is None:
                    cur = [t, None, 0, 0]
                if el > cur[2]:
                    cur[2], cur[3] = el, t
            elif cur is not None and cur[1] is None and step > 0:
                if cur[2] > 15:
                    passes.append({"name": name.replace(" ", "-"),
                                   "aos": int(cur[0].timestamp()),
                                   "los": int(t.timestamp()),
                                   "elev": round(cur[2], 1),
                                   "freq": WANT[name], "az": ""})
                cur = None
        if cur is not None and cur[1] is None and cur[2] > 15:
            passes.append({"name": name.replace(" ", "-"),
                           "aos": int(cur[0].timestamp()),
                           "los": int((now + dt.timedelta(hours=48)).timestamp()),
                           "elev": round(cur[2], 1), "freq": WANT[name], "az": ""})
    passes.sort(key=lambda p: p["aos"])
    try:  # queue the next APT pass for capture_pass.py
        apt = [p for p in passes if p["freq"].startswith("137.1") and float(p["elev"]) >= 15]
        if apt:
            n = apt[0]
            with open(os.path.join(HERE, "nextpass.json"), "w") as f:
                json.dump({"name": n["name"], "aos": n["aos"], "los": n["los"],
                           "elev": n["elev"], "freq_mhz": float(n["freq"].split()[0]),
                           "freq": n["freq"]}, f)
    except Exception as e:
        print("nextpass:", e, flush=True)
    body = json.dumps({"passes": passes[:14]}).encode()
    req = urllib.request.Request(BASE + "/api/sdrpass", data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    print("sdrpass:", urllib.request.urlopen(req, timeout=10).read().decode()[:60],
          "| passes:", len(passes), flush=True)

main()
