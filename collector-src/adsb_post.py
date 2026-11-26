#!/usr/bin/env python3
"""readsb aircraft.json -> ZENTRALE /api/adsb.
Distance to the observer from location.txt (LAT,LON,ALT)."""
import json, math, os, urllib.request

D = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for line in open(os.path.join(D, "dash.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip().strip('"').strip("'")
BASE = ENV.get("DASH_URL", "http://127.0.0.1:8135/api/sdr").rsplit("/api/", 1)[0]
TOK = ENV.get("DASH_TOKEN", "")

LAT, LON = 52.52, 13.40
loc = os.path.join(D, "location.txt")
if os.path.exists(loc):
    p = open(loc).read().split(",")
    LAT, LON = float(p[0]), float(p[1])

def dist_km(la, lo):
    if la is None or lo is None:
        return None
    p1, p2 = math.radians(LAT), math.radians(la)
    dl = math.radians(LON - lo)
    x = math.sin(p1)*math.sin(p2) + math.cos(p1)*math.cos(p2)*math.cos(dl)
    return round(6371.0 * math.acos(max(-1.0, min(1.0, x))))

try:
    data = json.load(open(os.path.join(D, "adsbjson", "aircraft.json")))
except Exception as e:
    print("adsb: no aircraft.json:", e)
    raise SystemExit(0)

ac = []
for a in data.get("aircraft", []):
    alt = a.get("alt_baro")
    if alt in (None, "unknown", "garbage"):
        alt = a.get("alt_geom")
    lat = a.get("lat"); lon = a.get("lon")
    d = dist_km(lat, lon)
    # only show aircraft with meaningful data
    if not (alt or a.get("flight") or d is not None):
        continue
    if d is not None and d > 500:
        continue
    ac.append({
        "icao": a.get("icao") or "-",
        "flight": (a.get("flight") or "").strip() or "-",
        "alt": str(alt) if alt not in (None, "unknown", "garbage") else None,
        "gs": str(int(a["gs_knots"])) if a.get("gs_knots") else None,
        "track": str(int(a.get("track", 0))) if a.get("track") is not None else None,
        "dist": str(d) if d is not None else None,
    })
ac.sort(key=lambda x: 1e9 if x["dist"] in (None, "-") else int(x["dist"]))
ac = ac[:12]

body = json.dumps({"ac": ac, "n": len(ac)}).encode()
req = urllib.request.Request(BASE + "/api/adsb", data=body,
    headers={"Content-Type": "application/json", "X-Dash-Token": TOK})
try:
    r = urllib.request.urlopen(req, timeout=15).read().decode()
    print("adsb:", r, "| ac:", len(ac))
except Exception as e:
    print("adsb POST error:", e)
