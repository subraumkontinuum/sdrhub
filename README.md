# SDRHUB — "SDR Live"

A self-hosted **receive-only SDR measuring stack** around a HackRF One:
an 18-band spectrum analyzer, ISM sensor decoding, ADS-B/AIS/APRS/ATC
watchers, weather-satellite pass prediction & capture, pager-band
monitoring — all feeding one lightweight web dashboard built on the
Python standard library.

Live instance: **https://sdr.monkeysheaven.de**

> **Legal notice (read first).** This project is **receive-only** — by
> design, every scanner emits nothing but band-energy statistics, burst
> counters and *unencrypted* sensor packets that any receiver could pick
> up. Decoding or even taking notice of encrypted or individual
> communications (TETRA BOS, GSM, private pager traffic) is a criminal
> offence in Germany (§ 27 TDDDG). See `README-package.md` for the full
> legal section — it is not optional decoration.

![dashboard](docs/assets/live.png)

## What it does

| Watcher | What it watches | How |
|---|---|---|
| `sweep_post.py` | Spectrum, 18 bands from 1–6000 MHz (FM broadcast, aviation, maritime, BOS, amateur, GSM/LTE/Wi-Fi, …) | full HackRF sweep, peaks/noise per band, 7-day baselines & anomaly alerts |
| `collect.sh` + `forward.py` | 433/868 MHz ISM sensors (weather stations, door contacts, TPMS, …) | 30 s IQ captures → `rtl_433 -F json` → POST |
| `capture_pass.py` / `sdrpass_post.py` | NOAA/METEOR APT weather satellites, 137 MHz | CelesTrak TLEs, next-pass windows, APT capture & spectrogram |
| `tetra_scan.py` | 410–430 MHz BOS band activity | mux flat-tops / carrier candidates only — **never audio, never decryption** |
| `pocsag_scan.py` | POCSAG pager band activity | burst counters only |
| `gsm_scan.py` / `dab_scan.py` | GSM & DAB band occupancy | band energy statistics |
| `aprs_post.py` / `ais_post.py` / `adsb_post.py` / `atc_post.py` | APRS (144.8 MHz), AIS maritime, ADS-B aircraft (via `readsb`), air-band activity | decoded *open* telemetry POSTed to the hub |

The dashboard (`server.py`, Python stdlib + SQLite) offers two operating
modes:

- **Proxy mode** — pulls a JSON state bundle from an upstream hub
  (in our case the ZENTRALE home dashboard) every 30 s
  (`SDRHUB_UPSTREAM=…`).
- **Ingest mode** — collectors POST directly to `/api/<key>` with an
  `X-Dash-Token` header (`SDRHUB_UPSTREAM` empty).

Both modes fill the same state; the browser only ever reads `/api/data`.
SQLite keeps history and baselines; new devices, new pager/APRS/AIS
entities and sweep anomalies trigger **Telegram alerts**; the download
portal (`download.html`) hands out ready-to-flash collector packages
(`build_package.py` builds a scrubbed, hash-summed `.tar.gz` and greps
the package for internal addresses/secrets before shipping it).

## Architecture

```
HackRF One (USB) ── Kali collector box ── collect.sh cycle
        │  sweep / rtl_433 / satellite / band watchers
        ▼
   POST /api/<key>  (X-Dash-Token)          or        pull from ZENTRALE
        ▼                                                ▲
   sdrhub server.py (stdlib HTTP + SQLite) ──────────────┘
        │  state.json cache · history · baselines · Telegram alerts
        ▼
   web/ — index (portal) · live (dashboard) · download (packages)
```

## Repo layout

```
sdrhub/
├── server.py            # dashboard server (stdlib, proxy+ingest, SQLite, alerts)
├── build_package.py     # builds the self-host package (.tar.gz + sha256, leak-scrub)
├── README-package.md    # end-user install & legal docs (English)
├── collector-src/       # 19 collectors/scripts + collect.sh cycle runner
├── web/                 # index.html (portal), live.html (dashboard), download.html
└── docs/                # GitHub Pages project page
```

## Self-hosting

Requirements: Linux (Debian 12 / Ubuntu 24.04 / Kali), HackRF One on USB,
Python ≥ 3.9 (stdlib only for the hub), packages `hackrf rtl_433
soapysdr-module-hackrf readsb`, a broadband antenna (137 MHz dipol for
satellites).

Shortest path:

```bash
tar xzf sdrhub-live-*.tar.gz && cd sdrhub-live-*   # or: python3 build_package.py
# collector: copy collector/ → ~/sdr, set DASH_URL/DASH_TOKEN in ~/sdr/dash.env
# hub:       set SDRHUB_* in .env (see README-package.md), then run server.py
```

All configuration is env-driven (`SDRHUB_PORT`, `SDRHUB_BIND`,
`SDRHUB_UPSTREAM`, `SDRHUB_TOKEN`, `SDRHUB_TG_TOKEN`, `SDRHUB_TG_CHAT`;
collectors read `DASH_URL`/`DASH_TOKEN` from `dash.env`). Tokens are
never in the repo — the real `.env` is git-ignored.

## No-tracking promise

Single-user self-host: no CDN, no external fonts, no analytics, no
third-party JS. The dashboard is vanilla HTML/CSS/JS; the hub is pure
Python stdlib.

## License & credits

Use at your own risk; legality is on you (see above). `rtl_433`,
`readsb` and `hackrf` tools are their respective authors'. Satellite TLEs
from CelesTrak.
