p = '/home/kali/sdr/collect.sh'
s = open(p).read()
anchor = '    timeout 90 python3 "$D/tetra_scan.py" 2>&1 | sed "s/^/[tetra] /"'
if 'aprs_post' not in s:
    add = anchor + (
        '\n    timeout 90 python3 "$D/aprs_post.py" 2>&1 | sed "s/^/[aprs] /"'
        '\n    timeout 90 python3 "$D/gsm_scan.py" 2>&1 | sed "s/^/[cells] /"'
        '\n    timeout 120 python3 "$D/dab_scan.py" 2>&1 | sed "s/^/[dab] /" || true'
    )
    assert anchor in s, "anchor not found"
    s = s.replace(anchor, add, 1)
    open(p, 'w').write(s)
    print('extended')
else:
    print('already')
