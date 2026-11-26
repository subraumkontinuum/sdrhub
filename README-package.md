# SDR Live — HackRF collector + dashboard for self-hosting

A complete measure-and-display stack for a HackRF One:
spectrum sweep (18 bands, 1–6000 MHz), 433/868-MHz sensor decoding
(rtl_433), ADS-B (readsb), weather-satellite passes (NOAA/METEOR APT),
an FM broadcast station list, and a lean web dashboard (`sdrhub`,
Python stdlib + SQLite).

**Receive-only.** See the "Legal" section below — that is not an optional
side note; it is enforced hard-coded in the scanners themselves.

## System requirements

- Linux (Debian 12 / Ubuntu 24.04 / Kali), x86_64 or ARM64
- HackRF One (original or compatible) on USB; works best connected
  directly to the machine (USB/IP or VM passthrough possible)
- Python ≥ 3.9, **no** third-party packages required for the dashboard
  (the collector uses numpy only for satellite sub-points)
- Packages: `hackrf libhackrf-dev rtl-433 soapysdr0.8-module-hackrf readsb`
  (on Debian 12: `soapysdr-module-hackrf`; `readsb` from the repo or built from source)
- Antenna: broadband rubber duck; for satellites a 137-MHz dipole by the window

## Installation (quick path)

```bash
# 1) Dependencies (Debian/Ubuntu)
sudo apt update
sudo apt install hackrf rtl-433 soapysdr-module-hackrf readsb python3

# 2) Unpack the package
tar xzf sdrhub-live-YYYYMMDD.tar.gz && cd sdrhub-live-YYYYMMDD

# 3) Set up the collector
mkdir -p ~/sdr
cp collector/*.py collector/collect.sh ~/sdr/
cp collector/dash.env.example ~/sdr/dash.env
nano ~/sdr/dash.env        # set DASH_TOKEN to your own value
chmod 600 ~/sdr/dash.env

# 4) Set up the dashboard (sdrhub) — ingest mode (leave UPSTREAM empty!)
mkdir -p ~/sdrhub-server
cp server/server.py ~/sdrhub-server/
cp -r server/web ~/sdrhub-server/
cat > ~/sdrhub-server/.env <<'EOF'
SDRHUB_PORT=8098
SDRHUB_TOKEN=<same token as in dash.env>
SDRHUB_UPSTREAM=
EOF

# 5) Manual test run
python3 ~/sdrhub-server/server.py      # -> http://localhost:8098
bash ~/sdr/collect.sh                  # second terminal; the first sweep takes ~3 min

# 6) Run persistently as services (systemd, user units)
mkdir -p ~/.config/systemd/user
cp systemd/*.example ~/.config/systemd/user/
cd ~/.config/systemd/user
mv sdr-collector.service.example sdr-collector.service
mv sdrhub.service.example sdrhub.service
systemctl --user daemon-reload
systemctl --user enable --now sdrhub sdr-collector
loginctl enable-linger $USER   # services keep running without an active login session
```

Notes:

- Run `hackrf_info` first; without a TCXO the frequency drifts at 137 MHz.
- The collector occupies the device serially (one sweep cycle ≈ 2–3 min).
  With `collect.sh --no-sweep` only the ISM path runs.
- `apt` package names vary by distro (`gqrx-sdr` instead of `gqrx`, etc.) —
  if a tool is missing: look up the distro's package names, don't guess.
- The satellite image chain (SatDump + sgp4 venv) is optional; without it,
  `capture_pass.py`/`sdrpass_post.py` only provide pass predictions from Celestrak.

## Architecture

```
hackrf_sweep ──► sweep_post.py ──┐
hackrf_transfer (30s CS8) ──► rtl_433 ──► forward.py ──┐
readsb (SoapySDR) ──► adsb_post.py ────────────────────┼─► POST /api/<key>
APRS/GSM/DAB/TETRA/POCSAG scanners ─────────────────────┤   (header X-Dash-Token)
sgp4 pass prediction ──► sdrpass_post.py ───────────────┘
                                   sdrhub (server.py) ──► web dashboard :8098
```

The collector reads the target URL and token from `~/sdr/dash.env`
(`DASH_URL`, `DASH_TOKEN`). `sdrhub` stores every POST with a timestamp in
`state.json` + `sdrhub.db` (7 days of history) and renders the dashboard.

## Legal (Germany — please take this seriously)

- **Receiving** public services (FM, DAB+, ADS-B, AIS, open ISM sensors)
  is legal. **Transmitting** with the HackRF is practically prohibited
  without an amateur radio licence (it is not a CE-certified device) —
  this project transmits nothing and cannot do so.
- Decoding, or even merely **taking notice of**, non-public communications
  (TETRA emergency-services radio, pager/POCSAG messages, GSM traffic
  channels) is already a criminal offence under § 27 TDDDG. That is why
  the TETRA/GSM/POCSAG scanners in this package output **only band energy,
  mux flat-tops and burst counters** — never addresses, message content
  or subscriber data. Do not change that.
- POCSAG address decoders exist elsewhere; do not add one to a setup like
  this, not even "just locally" or "for educational purposes only".

## License

MIT for the scripts in this package (collector, sdrhub). The tools used
(hackrf-tools, rtl_433, SoapySDR, readsb, SatDump) retain their own licenses.

## Support

This is a hobby project without any warranty. For hardware questions the
SDR community helps (r/RTLSDR, Funkamateur.de); the scanner scripts are
deliberately kept short and commented so they stay easy to adapt.
