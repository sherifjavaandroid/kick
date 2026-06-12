import os
from pathlib import Path
import sys

# Import TOR_INSTANCES from testtor.py
sys.path.insert(0, r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy")
from testtor import TOR_INSTANCES

bundle_dir = Path(r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy\tor-expert-bundle-windows-x86_64-15.0.3")

for inst in TOR_INSTANCES:
    id_dir = bundle_dir / inst["dir"]
    id_dir.mkdir(exist_ok=True)
    
    torrc_path = id_dir / "torrc"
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
    
    with open(torrc_path, "w") as f:
        f.write(content)
    print(f"Updated {torrc_path}")
