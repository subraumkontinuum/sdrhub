#!/usr/bin/env python3
"""Builds the public self-hosting package: sanitized collector scripts
+ sdrhub server + docs -> dl/sdrhub-live-<version>.tar.gz"""
import os, re, shutil, subprocess, hashlib, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "collector-src")
PKG = os.path.join(HERE, "package")
DL = os.path.join(HERE, "dl")
VERSION = datetime.date.today().strftime("%Y%m%d")
NAME = "sdrhub-live-" + VERSION

SKIP = {"patch_collect.py", "ais_dbg.py", "aprs_dbg.py"}

# Path/address sanitization
SUBS = [
    (re.compile(r"http://192\.168\.[0-9.]+:8135/api/sdr"), "http://127.0.0.1:8098/api/sdr"),
    (re.compile(r"http://127\.0\.0\.1:8135/api/sdr"), "http://127.0.0.1:8098/api/sdr"),
    (re.compile(r'"/home/kali/sdr"'), 'os.path.expanduser("~/sdr")'),
    (re.compile(r"'/home/kali/sdr'"), 'os.path.expanduser("~/sdr")'),
    (re.compile(r"^D=/home/kali/sdr$", re.M), 'D="${SDR_DIR:-$HOME/sdr}"'),
]

def sanitize(text):
    for pat, rep in SUBS:
        text = pat.sub(rep, text)
    return text

def main():
    if os.path.isdir(PKG):
        shutil.rmtree(PKG)
    root = os.path.join(PKG, NAME)
    col = os.path.join(root, "collector")
    os.makedirs(col)
    os.makedirs(os.path.join(root, "server"))
    os.makedirs(os.path.join(root, "systemd"))
    os.makedirs(DL, exist_ok=True)

    for fn in sorted(os.listdir(SRC)):
        if fn in SKIP or not (fn.endswith(".py") or fn.endswith(".sh")):
            continue
        text = open(os.path.join(SRC, fn)).read()
        out = sanitize(text)
        if "os.path.expanduser" in out and "import os" not in out:
            out = "import os\n" + out
        if fn == "collect.sh":
            out = out.replace("#!/usr/bin/env bash",
                              "#!/usr/bin/env bash\n# Set SDR_DIR=$HOME/sdr if the scripts live elsewhere")
        with open(os.path.join(col, fn), "w") as f:
            f.write(out)

    # dash.env.example
    with open(os.path.join(col, "dash.env.example"), "w") as f:
        f.write("# Target dashboard that the collector POSTs to:\n"
                "DASH_URL=http://127.0.0.1:8098/api/sdr\n"
                "# Token: freely choosable; must match SDRHUB_TOKEN in server/.env\n"
                "DASH_TOKEN=REPLACE-WITH-SECURE-TOKEN\n")

    for fn in ("server.py",):
        shutil.copy(os.path.join(HERE, fn), os.path.join(root, "server", fn))
    os.makedirs(os.path.join(root, "server", "web"), exist_ok=True)
    for fn in os.listdir(os.path.join(HERE, "web")):
        shutil.copy(os.path.join(HERE, "web", fn),
                    os.path.join(root, "server", "web", fn))

    shutil.copy(os.path.join(HERE, "README-package.md"), os.path.join(root, "README.md"))
    with open(os.path.join(root, "systemd", "sdr-collector.service.example"), "w") as f:
        f.write("[Unit]\nDescription=HackRF SDR Collector\nAfter=network-online.target\n\n"
                "[Service]\nType=simple\nExecStart=%h/sdr/collect.sh\nRestart=always\n"
                "RestartSec=5\n\n[Install]\nWantedBy=default.target\n")
    with open(os.path.join(root, "systemd", "sdrhub.service.example"), "w") as f:
        f.write("[Unit]\nDescription=SDR Live Dashboard (sdrhub)\n\n[Service]\n"
                "Type=simple\nWorkingDirectory=%h/sdrhub-server\n"
                "ExecStart=/usr/bin/python3 %h/sdrhub-server/server.py\nRestart=always\n\n"
                "[Install]\nWantedBy=default.target\n")

    tar = os.path.join(DL, NAME + ".tar.gz")
    if os.path.exists(tar):
        os.remove(tar)
    subprocess.run(["tar", "czf", tar, "-C", PKG, NAME], check=True)
    h = hashlib.sha256(open(tar, "rb").read()).hexdigest()
    with open(tar + ".sha256", "w") as f:
        f.write(h + "  " + os.path.basename(tar) + "\n")
    print("built:", tar, os.path.getsize(tar), "bytes")
    print("sha256:", h)

    # Safety net: no secrets/internal addresses left in the package
    bad = subprocess.run(["grep", "-rn", "-E",
        r"192\.168|monkeysheaven|DASH_TOKEN=.{8,}|/home/kali", root],
        capture_output=True, text=True).stdout
    leaks = [l for l in bad.splitlines()
             if "REPLACE-WITH-SECURE-TOKEN" not in l and "127.0.0.1" not in l]
    if leaks:
        print("!!! LEAKS IN PACKAGE !!!")
        print("\n".join(leaks))
        raise SystemExit(1)
    print("sanity: no internal addresses/secrets in package")

if __name__ == "__main__":
    main()
