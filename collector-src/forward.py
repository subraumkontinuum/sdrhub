#!/usr/bin/env python3
"""Reads rtl_433 JSON lines from stdin, keeps the latest state per transmitter
and posts a snapshot to ZENTRALE (/api/sdr) every 30 s."""
import sys, json, time, os, collections, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
try:
    for ln in open(os.path.join(HERE, "dash.env")):
        if "=" in ln:
            k, v = ln.split("=", 1)
            ENV[k.strip()] = v.strip()
except FileNotFoundError:
    pass
URL = ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr")
TOK = ENV.get("DASH_TOKEN", "")

SKIP = {"time", "duration_ns", "sample_pos", "signal_rssi", "fuzz", "level",
        "rssi", "snr", "raw_message", "tristate", "mic", "ext", "model",
        "count", "last"}

devs = {}
total = 0
win = collections.deque()
last_post = time.time()
STATE = os.path.join(HERE, "state.json")
try:
    _st = json.load(open(STATE))
    devs = _st.get("devs", {})
    total = _st.get("total", 0)
    _now = time.time()
    win = collections.deque(t for t in _st.get("win", []) if _now - t <= 60)
except Exception:
    pass


def key(d):
    m = d.get("model", "?")
    if "id" in d:
        return "%s|id%s" % (m, d["id"])
    if "housecode" in d:
        return "%s|hc%s|ch%s" % (m, d["housecode"], d.get("channel", "?"))
    if "channel" in d:
        return "%s|ch%s" % (m, d["channel"])
    return m


def post():
    now = time.time()
    while win and now - win[0] > 60:
        win.popleft()
    body = {"devices": sorted(devs.values(), key=lambda d: -d.get("count", 0)),
            "total": total, "rate": len(win)}
    try:
        req = urllib.request.Request(
            URL, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json",
                     "X-Dash-Token": TOK})
        urllib.request.urlopen(req, timeout=10).read()
        try:
            json.dump({"devs": devs, "total": total, "win": list(win)},
                      open(STATE + ".tmp", "w"))
            os.replace(STATE + ".tmp", STATE)
        except Exception:
            pass
    except Exception as e:
        print("post failed: %s" % e, file=sys.stderr)


for line in sys.stdin:
    line = line.strip()
    if not line.startswith("{"):
        continue
    try:
        d = json.loads(line)
    except Exception:
        continue
    total += 1
    win.append(time.time())
    k = key(d)
    e = devs.get(k) or {"model": d.get("model", "?")}
    for f, v in d.items():
        if f in SKIP or not isinstance(v, (str, int, float, bool)):
            continue
        e[f] = v
    e["count"] = e.get("count", 0) + 1
    e["last"] = time.strftime("%H:%M:%S")
    devs[k] = e
    if len(devs) > 60:
        for drop in sorted(devs, key=lambda x: devs[x].get("count", 0))[:len(devs) - 60]:
            del devs[drop]
    if time.time() - last_post > 30:
        post()
        last_post = time.time()
post()
