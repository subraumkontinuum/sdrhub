#!/usr/bin/env python3
"""SDR Live - public dashboard + download portal for the HackRF collector.

Operating modes (env-driven, .env in the project directory):
  SDRHUB_UPSTREAM=http://127.0.0.1:8135/api/status
      -> Proxy mode: pulls the SDR keys from a ZENTRALE every 30 s.
  SDRHUB_UPSTREAM= (empty)
      -> Ingest mode: the collector POSTs /api/<key> with the X-Dash-Token header.

Both modes fill the same state; the dashboard reads /api/data.
"""
import json
import os
import queue
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, unquote

HERE = os.path.dirname(os.path.abspath(__file__))

ENV = {}
_envp = os.path.join(HERE, ".env")
if os.path.exists(_envp):
    for ln in open(_envp):
        if "=" in ln and not ln.strip().startswith("#"):
            k, v = ln.split("=", 1)
            ENV[k.strip()] = v.strip()

def env(k, d=""):
    return os.environ.get(k) or ENV.get(k, d)

PORT = int(env("SDRHUB_PORT", "8098"))
BIND = env("SDRHUB_BIND", "0.0.0.0")
UPSTREAM = env("SDRHUB_UPSTREAM", "")          # empty => ingest mode
_u = urlparse(UPSTREAM)
UP_BASE = f"{_u.scheme}://{_u.netloc}" if UPSTREAM else ""
TOKEN = env("SDRHUB_TOKEN", "")                # for POST /api/*
STATE_PATH = os.path.join(HERE, "state.json")
DB_PATH = os.path.join(HERE, "sdrhub.db")
START = time.time()

KEYS = ["sdr", "sdrspec", "adsb", "sdrpass", "sdrimg", "ais", "atc", "sonde",
        "tetrast", "cells", "dab", "aprs", "pocsag", "passes"]

# --- Live waterfall (Collector -> Hub -> Browser via SSE) ---
_live = {"mhz": 0, "until": 0}
_frames = deque(maxlen=400)
_subs = []
_subs_lock = threading.Lock()

_lock = threading.Lock()
_state = {"system": {}, "updated": 0}
if os.path.exists(STATE_PATH):
    try:
        _state = json.load(open(STATE_PATH))
    except Exception:
        pass


def save_state():
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(_state, f)
    os.replace(tmp, STATE_PATH)


def db_init():
    c = sqlite3.connect(DB_PATH)
    c.execute("CREATE TABLE IF NOT EXISTS sdr_log(key TEXT, ts INTEGER,"
              " payload TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS ix ON sdr_log(key, ts DESC)")
    c.execute("CREATE TABLE IF NOT EXISTS hist(metric TEXT, ts INTEGER,"
              " v REAL)")
    c.execute("CREATE INDEX IF NOT EXISTS ixh ON hist(metric, ts DESC)")
    c.execute("CREATE TABLE IF NOT EXISTS frames(ts INTEGER, mhz REAL,"
              " bins TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS alarm_seen(kind TEXT, id TEXT,"
              " first INTEGER, PRIMARY KEY(kind, id))")
    c.execute("CREATE TABLE IF NOT EXISTS alarm_sent(kind TEXT, ts INTEGER)")
    c.commit()
    return c


def sample_hist(sysd):
    """Write compact per-poll metrics into hist() (Funzel diagnostics)."""
    now = int(time.time())
    out = {}
    try:
        s = sysd.get("sdr", {})
        out["ev"] = sum(int(float(d.get("count") or 0))
                        for d in s.get("devices", []))
        spec = sysd.get("sdrspec", {})
        pk = [float(b.get("peak_dbm") or -120) for b in spec.get("bands", [])]
        out["peak"] = max(pk) if pk else -120
        for b in spec.get("bands", []):
            nm = str(b.get("name") or "")
            if nm:
                try:
                    out["pb:" + nm] = float(b.get("peak_dbm") or -120)
                    out["nz:" + nm] = float(b.get("noise_dbm") or -120)
                except (TypeError, ValueError):
                    pass
        out["adsb"] = len((sysd.get("adsb") or {}).get("ac", []))
        out["tetra"] = float((sysd.get("tetrast") or {}).get("carriers") or 0)
        cs = sysd.get("cells") or {}
        out["cells"] = len(cs.get("bands", [])) + len(cs.get("carriers", []))
        out["dab"] = len((sysd.get("dab") or {}).get("muxes", []))
        out["aprs"] = float((sysd.get("aprs") or {}).get("n") or 0)
        out["pocsag"] = float((sysd.get("pocsag") or {}).get("bursts") or 0)
        out["ais"] = len((sysd.get("ais") or {}).get("ships", []))
    except Exception:
        return
    c = db_init()
    for k, v in out.items():
        try:
            c.execute("INSERT INTO hist VALUES(?,?,?)", (k, now, float(v)))
        except Exception:
            pass
    c.execute("DELETE FROM hist WHERE ts < ?", (now - 8 * 86400,))
    c.execute("DELETE FROM frames WHERE ts < ?", (now - 3 * 86400,))
    c.commit()
    c.close()


def send_tg(text):
    tok, chat = env("SDRHUB_TG_TOKEN"), env("SDRHUB_TG_CHAT")
    if not tok or not chat:
        return False
    try:
        raw = json.dumps({"chat_id": chat, "text": text}).encode()
        req = urllib.request.Request(
            "https://api.telegram.org/bot%s/sendMessage" % tok,
            data=raw, headers={"Content-Type": "application/json"})
        for attempt in range(3):
            try:
                urllib.request.urlopen(req, timeout=10).read()
                return True
            except (urllib.error.URLError, OSError):
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
    except Exception:
        return False


class Alarm(threading.Thread):
    """TG alerts: collector silent, new archive radio devices, pager channels,
    APRS stations, AIS MMSIs. With cooldown."""
    def __init__(self):
        super().__init__(daemon=True)
        self._arch_ts = 0

    def _seen(self, c, kind, ident):
        row = c.execute("SELECT 1 FROM alarm_seen WHERE kind=? AND id=?",
                        (kind, ident)).fetchone()
        if not row:
            c.execute("INSERT INTO alarm_seen VALUES(?,?,?)",
                      (kind, ident, int(time.time())))
            c.commit()
            return True
        return False

    def _fire(self, c, kind, text):
        if getattr(self, "_seed", False):
            return
        cd = {"collector-down": 6 * 3600}.get(kind, 24 * 3600)
        last = c.execute("SELECT MAX(ts) FROM alarm_sent WHERE kind=?",
                         (kind,)).fetchone()[0] or 0
        if time.time() - last < cd:
            return
        if send_tg("📡 SDR-Hub: " + text):
            c.execute("INSERT INTO alarm_sent VALUES(?,?)",
                      (kind, int(time.time())))
            c.commit()

    def run(self):
        time.sleep(60)
        while True:
            try:
                c = db_init()
                self._seed = not c.execute(
                    "SELECT 1 FROM alarm_seen LIMIT 1").fetchone()
                now = time.time()
                with _lock:
                    upd = _state.get("updated", 0)
                    sysd = dict(_state.get("system", {}))
                if UPSTREAM and upd and now - upd > 1500:
                    self._fire(c, "collector-down",
                               "Collector silent for >25 min (last seen %s)"
                               % time.strftime("%H:%M",
                                               time.localtime(upd)))
                if UPSTREAM and sysd and now - self._arch_ts > 1800:
                    self._arch_ts = now
                    try:
                        url = UP_BASE + "/api/sdrarch"
                        req = urllib.request.Request(
                            url, headers={"User-Agent": "sdrhub/1.0"})
                        arch = json.load(urllib.request.urlopen(req,
                                                                timeout=30))
                        for d in arch.get("devs", [])[:400]:
                            if self._seen(c, "arch", d.get("key", "?")):
                                self._fire(c, "arch-new",
                                           "New radio device in archive: %s"
                                           % d.get("model", "?"))
                    except Exception:
                        pass
                for kind, src, pick in (
                        ("pocsag-ch", "pocsag", lambda x: str(x.get("f"))),
                        ("aprs-cs", "aprs",
                         lambda x: str(x.get("c") or x.get("call"))),
                        ("ais-mmsi", "ais", lambda x: str(x.get("mmsi")))):
                    d = sysd.get(src) or {}
                    for it in (d.get("chans") or d.get("pkts")
                               or d.get("ships") or [])[:60]:
                        ident = pick(it)
                        if not ident or ident in ("None", "?"):
                            continue
                        if self._seen(c, kind, ident):
                            nm = {"pocsag-ch": "New pager channel %s MHz" % ident,
                                  "aprs-cs": "New APRS station %s" % ident,
                                  "ais-mmsi": "New AIS vessel %s" % ident}[kind]
                            self._fire(c, kind, nm)
                if UPSTREAM and sysd.get("sdrspec"):
                    for b in (sysd["sdrspec"].get("bands") or []):
                        band = str(b.get("name") or "")
                        if not band:
                            continue
                        for prf, lbl in (("pb", "Peak"), ("nz", "Noise")):
                            key = prf + ":" + band
                            try:
                                v = float((b.get("peak_dbm") if prf == "pb"
                                           else b.get("noise_dbm")) or -120)
                            except (TypeError, ValueError):
                                continue
                            n, avg, ss = c.execute(
                                "SELECT COUNT(*),AVG(v),SUM(v*v) FROM hist"
                                " WHERE metric=? AND ts>? AND ts<?",
                                (key, now - 7 * 86400,
                                 now - 3600)).fetchone()
                            if n < 120:
                                continue
                            sd = max(ss / n - avg * avg, 0.0) ** 0.5
                            if v - avg > max(3.5 * sd, 8.0) and v > -70:
                                self._fire(c, "anom-" + key.replace(":", "-"),
                                           "Sweep anomaly %s: %s %.1f dBm"
                                           " vs. avg %.1f ± %.1f (7d)"
                                           % (band, lbl, v, avg, sd))
                c.close()
            except Exception:
                pass
            time.sleep(120)


class Poller(threading.Thread):
    """Proxy mode: fetch ZENTRALE's /api/status every 30 s."""
    def run(self):
        url = UPSTREAM
        while True:
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "sdrhub/1.0"})
                d = json.load(urllib.request.urlopen(req, timeout=40))
                sysd = d.get("system", {}) or {}
                with _lock:
                    for k in KEYS:
                        if k in sysd:
                            _state["system"][k] = sysd[k]
                    _state["updated"] = int(time.time())
                save_state()
                sample_hist(sysd)
            except Exception as e:
                with _lock:
                    _state["upstream_error"] = str(e)[:200]
            time.sleep(int(env("SDRHUB_POLL", "45")))


class H(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        pass

    def send_json(self, obj, code=200):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_page(self, name, code=200):
        try:
            with open(os.path.join(HERE, "web", name), "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            self.send_error(404)
            return
        ctype = ("text/html; charset=utf-8" if name.endswith(".html")
                 else "text/plain; charset=utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(raw)

    # ---------------- GET ----------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self.send_page("index.html")
        if path in ("/live", "/live.html"):
            return self.send_page("live.html")
        if path in ("/download", "/download.html"):
            return self.send_page("download.html")
        if path == "/api/data":
            with _lock:
                out = dict(_state)
            out["mode"] = "proxy" if UPSTREAM else "ingest"
            out["uptime_s"] = int(time.time() - START)
            return self.send_json(out)
        if path == "/api/history":
            q = dict(kv.split("=", 1) for kv in
                     (urlparse(self.path).query or "").split("&")
                     if "=" in kv)
            key = re.sub(r"[^a-z]", "", (q.get("key") or ""))[:20]
            c = db_init()
            pts = [json.loads(r[0]) for r in c.execute(
                "SELECT payload FROM sdr_log WHERE key=? ORDER BY ts DESC"
                " LIMIT 60", (key,))]
            c.close()
            return self.send_json({"key": key, "points": pts[::-1]})
        if path == "/api/hist":
            q = dict(kv.split("=", 1) for kv in
                     (urlparse(self.path).query or "").split("&")
                     if "=" in kv)
            hours = min(max(int(q.get("h") or 24), 1), 720)
            c = db_init()
            out = {}
            for m, in c.execute("SELECT DISTINCT metric FROM hist"):
                rows = c.execute(
                    "SELECT ts, v FROM hist WHERE metric=? AND ts>=?"
                    " ORDER BY ts", (m, int(time.time()) - hours * 3600)
                ).fetchall()
                if len(rows) > 240:  # bucket-downsample
                    step = len(rows) // 240 + 1
                    rows = [rows[i] for i in range(0, len(rows), step)]
                out[m] = [[r[0], round(r[1], 2)] for r in rows]
            c.close()
            return self.send_json(out)
        if path == "/api/live/cmd":
            with _lock:
                lv = dict(_live)
            lv["active"] = lv["until"] > time.time()
            return self.send_json(lv)
        if path == "/api/frames":  # Raw frames for ML/analysis
            q = dict(kv.split("=", 1) for kv in
                     (urlparse(self.path).query or "").split("&")
                     if "=" in kv)
            try:
                hh = max(1, min(int(q.get("h") or 6), 168))
            except (ValueError, TypeError):
                hh = 6
            c = db()
            rows = c.execute(
                "SELECT ts,mhz,bins FROM frames WHERE ts>?"
                " ORDER BY ts DESC LIMIT 20000",
                (int(time.time()) - hh * 3600,)).fetchall()
            c.close()
            return self.send_json(
                {"frames": [{"ts": r[0], "mhz": r[1],
                             "bins": json.loads(r[2])} for r in rows]})
        if path == "/api/live/stream":  # SSE for the browser
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = queue.Queue(maxsize=50)
            with _subs_lock:
                _subs.append(q)
            try:
                for fr in list(_frames)[-3:]:
                    self.wfile.write(
                        ("data: " + json.dumps(fr) + "\n\n").encode())
                end = time.time() + 240
                while time.time() < end:
                    try:
                        fr = q.get(timeout=15)
                        self.wfile.write(
                            ("data: " + json.dumps(fr) + "\n\n").encode())
                    except queue.Empty:
                        self.wfile.write(b": ka\n\n")
            except Exception:
                pass
            finally:
                with _subs_lock:
                    if q in _subs:
                        _subs.remove(q)
            return
        if path == "/api/files":
            files = []
            d = os.path.join(HERE, "dl")
            if os.path.isdir(d):
                for n in sorted(os.listdir(d), reverse=True):
                    if not n.endswith(".tar.gz"):
                        continue
                    shap = os.path.join(d, n + ".sha256")
                    sha = open(shap).read().split()[0] if os.path.exists(shap) else "?"
                    files.append({"name": n,
                                  "size": os.path.getsize(os.path.join(d, n)),
                                  "sha256": sha})
            return self.send_json({"files": files})
        if path.startswith("/dl/"):
            name = unquote(path[4:])
            fp = os.path.join(HERE, "dl", name)
            if "/" in name or ".." in name or not os.path.isfile(fp):
                return self.send_error(404)
            with open(fp, "rb") as f:
                raw = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Content-Disposition",
                             'attachment; filename="%s"' % name)
            self.end_headers()
            self.wfile.write(raw)
            return
        # Proxy mode: pass through ZENTRALE's SDR endpoints
        if UPSTREAM and (path in ("/api/sdrwf", "/api/sdrarch", "/api/sdrimgs",
                                  "/api/sdrlog", "/sdrimg.png")
                         or path.startswith("/sdrimg/f/")):
            url = UP_BASE + path
            qs = urlparse(self.path).query
            if qs:
                url += "?" + qs
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "sdrhub/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
            except Exception:
                return self.send_error(502)
            self.send_response(200)
            self.send_header("Content-Type",
                             "image/png" if path.endswith(".png")
                             or "/sdrimg/f/" in path else "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_error(404)

    # ---------------- POST (ingest mode + live channels) ----------------
    def do_POST(self):
        path = urlparse(self.path).path
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n > 2_000_000:
            return self.send_error(400)
        # Live channels: available in both modes
        if path in ("/api/livereq", "/api/livestop"):
            body = {}
            if n:
                try:
                    body = json.loads(self.rfile.read(n).decode())
                except Exception:
                    body = {}
            with _lock:
                if path == "/api/livestop":
                    _live["mhz"], _live["until"] = 0, 0
                else:
                    mhz = float(body.get("mhz") or 0)
                    busy = (_live["mhz"] and mhz != _live["mhz"]
                            and _live["until"] > time.time())
                    if busy:
                        return self.send_json(
                            {"error": "live occupied (MHz %s)" % _live["mhz"]},
                            409)
                    _live["mhz"] = mhz
                    _live["until"] = int(time.time()) + 300
            return self.send_json({"ok": True, "live": dict(_live)})
        if path in ("/api/liveframe", "/api/passes"):
            if TOKEN and self.headers.get("X-Dash-Token", "") != TOKEN:
                return self.send_json({"error": "token missing/wrong"}, 401)
            if not n:
                return self.send_error(400)
            try:
                payload = json.loads(self.rfile.read(n).decode())
            except Exception:
                return self.send_error(400)
            now = int(time.time())
            if path == "/api/liveframe":
                bins = [round(float(b), 1) for b in payload.get("bins", [])][:600]
                if not bins:
                    return self.send_error(400)
                fr = {"ts": payload.get("ts") or now,
                      "mhz": payload.get("mhz"), "sr": payload.get("sr"),
                      "bins": bins}
                _frames.append(fr)
                with _subs_lock:
                    for sub in _subs:
                        try:
                            sub.put_nowait(fr)
                        except queue.Full:
                            pass
                c = db_init()
                c.execute("INSERT INTO frames VALUES(?,?,?)",
                          (now, float(fr.get("mhz") or 0),
                           json.dumps(bins[::2])))
                c.commit()
                c.close()
                return self.send_json({"ok": True, "frames": len(_frames)})
            with _lock:
                payload["age"] = 0
                payload["up"] = True
                _state["system"]["passes"] = payload
                _state["updated"] = now
                save_state()
            return self.send_json({"ok": True, "key": "passes"})
        if UPSTREAM:
            if n:
                self.rfile.read(n)
            return self.send_json({"error": "proxy-mode: ingest disabled"}, 403)
        m = re.fullmatch(r"/api/([a-z]+)", path)
        if not m or m.group(1) not in KEYS:
            return self.send_error(404)
        if TOKEN and self.headers.get("X-Dash-Token", "") != TOKEN:
            return self.send_json({"error": "token missing/wrong"}, 401)
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0 or n > 2_000_000:
            return self.send_error(400)
        try:
            payload = json.loads(self.rfile.read(n).decode())
        except Exception:
            return self.send_error(400)
        key = m.group(1)
        now = int(time.time())
        with _lock:
            payload.setdefault("age", 0)
            payload["age"] = 0
            payload["up"] = True
            _state["system"][key] = payload
            _state["updated"] = now
            save_state()
        c = db_init()
        c.execute("INSERT INTO sdr_log VALUES(?,?,?)",
                  (key, now, json.dumps(payload)))
        c.execute("DELETE FROM sdr_log WHERE ts < ?", (now - 7 * 86400,))
        c.commit()
        c.close()
        self.send_json({"ok": True, "key": key})


def main():
    if UPSTREAM:
        Poller(daemon=True).start()
    db_init()
    Alarm().start()
    srv = ThreadingHTTPServer((BIND, PORT), H)
    print("sdrhub on :%d  mode=%s" % (PORT, "proxy" if UPSTREAM else "ingest"),
          flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
