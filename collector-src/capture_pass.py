#!/usr/bin/env python3
"""NOAA-APT capture: next pass from nextpass.json -> record cs8,
satdump decodes, colored PNG -> POST /api/sdrimg."""
import json, os, subprocess, time, base64, glob, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for ln in open(os.path.join(HERE, "dash.env")):
    if "=" in ln:
        k, v = ln.split("=", 1)
        ENV[k.strip()] = v.strip()
BASE = ENV.get("DASH_URL", "http://127.0.0.1:8098/api/sdr").rsplit("/api/", 1)[0]
TOK = ENV.get("DASH_TOKEN", "")
SATD = ("/usr/bin/satdump" if os.path.isdir("/usr/lib/satdump/plugins")
        else os.path.join(HERE, "satdump", "usr", "bin", "satdump"))
LIB = os.path.join(HERE, "satdump", "usr", "lib")
RATE = 2000000  # HackRF minimum 2 Msps

def main():
    try:
        nxt = json.load(open(os.path.join(HERE, "nextpass.json")))
    except Exception:
        print("no nextpass.json", flush=True)
        return
    now = time.time()
    aos, los = int(nxt["aos"]), int(nxt["los"])
    if now > los - 120:
        print("pass over, waiting for the next nextpass.json", flush=True)
        return
    if aos - now > 240:
        return
    if now < aos:
        time.sleep(aos - now)
    dur = int(min(los + 30, time.time() + 16 * 60) - time.time())
    f = os.path.join(HERE, "apt_in.cs8")
    freq = str(int(nxt["freq_mhz"] * 1e6))
    print("recording", nxt["name"], freq, dur, "s", flush=True)
    subprocess.run(["timeout", "-s", "INT", str(dur), "hackrf_transfer",
                    "-r", f, "-f", freq, "-s", str(RATE),
                    "-l", "40", "-g", "50", "-a", "0"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out = os.path.join(HERE, "aptout")
    os.makedirs(out, exist_ok=True)
    for old in glob.glob(os.path.join(out, "*")):
        os.remove(old)
    env = dict(os.environ, LD_LIBRARY_PATH=LIB) if SATD != "/usr/bin/satdump" else dict(os.environ)
    pipe = "noaa_apt"
    if "LRPT" in nxt.get("freq", ""):
        pipe = "meteor_m2_lrpt"
    args = [SATD, pipe, "file", f, out,
            "--samplerate", str(RATE), "--baseband_format", "cs8",
            "--output_format", "png", "--dc_block", "true"]
    if pipe == "noaa_apt" and "NOAA" in nxt.get("name", ""):
        sat = "18" if "NOAA 18" in nxt.get("name", "") else "19"
        args += ["--sat_id", sat]
    r = subprocess.run(args,
                       env=env, capture_output=True, text=True)
    print("satdump rc", r.returncode, (r.stderr or r.stdout or "")[-200:], flush=True)
    if r.returncode != 0:
        keep = os.path.join(HERE, "apt_keep_%d.cs8" % int(nxt["aos"]))
        os.replace(f, keep)
        print("kept IQ:", keep, flush=True)
        return
    os.remove(f)
    allp = glob.glob(os.path.join(out, "*.png"))
    pngs = [p for p in allp if "color" in os.path.basename(p).lower()] or allp
    if not pngs:
        print("no png", flush=True)
        return
    best = max(pngs, key=os.path.getsize)
    raw = open(best, "rb").read()
    if len(raw) > 5_500_000:
        print("png too large", len(raw), flush=True)
        return
    body = json.dumps({"png": base64.b64encode(raw).decode(),
                       "sat": nxt["name"],
                       "ts": int(nxt["aos"])}).encode()
    req = urllib.request.Request(BASE + "/api/sdrimg", data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Dash-Token": TOK})
    print("sdrimg:", urllib.request.urlopen(req, timeout=30).read().decode()[:60],
          "|", os.path.basename(best), flush=True)

main()
