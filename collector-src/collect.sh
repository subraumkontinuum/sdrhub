#!/usr/bin/env bash
# HackRF time sharing: 433/868 ISM -> rtl_433 -> ZENTRALE; plus spectrum sweep,
# ADS-B (readsb) and NOAA pass prediction in the cycle.
set -u
D=/home/kali/sdr
CYC=0
while :; do
  python3 "$D/capture_pass.py" 2>&1 | grep -v '^$' | tail -4
  CYC=$((CYC+1))
  for F in 433920000 868350000; do
    timeout -s INT 30 hackrf_transfer -r "$D/chunk_$F.cs8" -f "$F" -s 2000000 -l 40 -g 62 -a 0 >/dev/null 2>&1
    timeout 180 rtl_433 -F json -r "$D/chunk_$F.cs8" -f "$F" -R -302 2>/dev/null | python3 "$D/forward.py"
    rm -f "$D/chunk_$F.cs8"
    sleep 2
  done
  if [ "${1:-}" != "--no-sweep" ]; then
    timeout 180 python3 "$D/sweep_post.py" 2>&1 | tail -1
    sleep 2
    timeout 90 python3 "$D/tetra_scan.py" 2>&1 | sed "s/^/[tetra] /"
    timeout 90 python3 "$D/aprs_post.py" 2>&1 | sed "s/^/[aprs] /"
    timeout 90 python3 "$D/gsm_scan.py" 2>&1 | sed "s/^/[cells] /"
    timeout 120 python3 "$D/dab_scan.py" 2>&1 | sed "s/^/[dab] /" || true
    timeout 60 python3 "$D/pocsag_scan.py" 2>&1 | sed "s/^/[pager] /" || true
  fi
  rm -rf "$D/adsbjson"
  timeout -s INT 60 readsb --device-type soapysdr --soapy-device "driver=hackrf" --soapy-gain-element "amp:14" --soapy-gain-element "lna:42" --soapy-gain-element "vga:50" --write-json "$D/adsbjson" --quiet >/dev/null 2>&1
  python3 "$D/adsb_post.py" 2>&1 | tail -1
  if [ $((CYC % 8)) -eq 1 ] && [ -x "$D/venv/bin/python" ]; then
    timeout 120 "$D/venv/bin/python" "$D/sdrpass_post.py" 2>&1 | tail -1
  fi
done
