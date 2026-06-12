"""
fix_torrc_multi6.py
-------------------
Regenerates torrc files to EXACTLY match kick-multi6-native.py's TOR_INSTANCES.

kick-multi6-native.py uses:
  - 12 instances, dirs tor/tor2/.../tor12
  - Control ports: 9051, 9061, 9071, 9081, 9091, 9101, 9111, 9121, 9131, 9141, 9151, 9161
  - SOCKS ports in ranges starting at 9050 (15 ports per instance, step 2)

Run this ONCE before running kick-multi6-native.py.
"""

from pathlib import Path

BUNDLE_DIR = Path(__file__).resolve().parent / "tor-expert-bundle-windows-x86_64-15.0.3"

TOR_INSTANCES = [
    {"dir": "tor",   "data": "data",   "control": 9051, "socks": list(range(9050, 9079, 2))},
    {"dir": "tor2",  "data": "data2",  "control": 9061, "socks": list(range(9080, 9109, 2))},
    {"dir": "tor3",  "data": "data3",  "control": 9071, "socks": list(range(9110, 9139, 2))},
    {"dir": "tor4",  "data": "data4",  "control": 9081, "socks": list(range(9140, 9169, 2))},
    {"dir": "tor5",  "data": "data5",  "control": 9091, "socks": list(range(9240, 9269, 2))},
    {"dir": "tor6",  "data": "data6",  "control": 9101, "socks": list(range(9200, 9229, 2))},
    {"dir": "tor7",  "data": "data7",  "control": 9111, "socks": list(range(9280, 9309, 2))},
    {"dir": "tor8",  "data": "data8",  "control": 9121, "socks": list(range(9310, 9339, 2))},
    {"dir": "tor9",  "data": "data9",  "control": 9131, "socks": list(range(9340, 9369, 2))},
    {"dir": "tor10", "data": "data10", "control": 9141, "socks": list(range(9370, 9399, 2))},
    {"dir": "tor11", "data": "data11", "control": 9151, "socks": list(range(9400, 9429, 2))},
    {"dir": "tor12", "data": "data12", "control": 9161, "socks": list(range(9430, 9459, 2))},
]

print(f"Bundle dir: {BUNDLE_DIR}")
print(f"Updating {len(TOR_INSTANCES)} torrc files...\n")

for inst in TOR_INSTANCES:
    inst_dir = BUNDLE_DIR / inst["dir"]
    inst_dir.mkdir(parents=True, exist_ok=True)

    torrc_path = inst_dir / "torrc"

    content = ""
    for port in inst["socks"]:
        content += f"SocksPort {port}\n"
    content += f"ControlPort {inst['control']}\n"
    content += "CookieAuthentication 0\n"
    content += f"DataDirectory ../{inst['data']}\n"
    content += "MaxCircuitDirtiness 120\n"
    content += "MaxClientCircuitsPending 64\n"
    content += "CircuitBuildTimeout 30\n"
    content += "LearnCircuitBuildTimeout 0\n"

    with open(torrc_path, "w", newline="\n") as f:
        f.write(content)

    socks_count = len(inst["socks"])
    print(f"  [{inst['dir']:6s}]  ControlPort={inst['control']}  "
          f"SocksPorts={inst['socks'][0]}-{inst['socks'][-1]} ({socks_count} ports)  -> {torrc_path}")

print("\n[+] All torrc files updated. You can now run kick-multi6-native.py")
