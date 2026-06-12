import socket
import re
import os

def find_free_ports(start_port, count):
    ports = []
    port = start_port
    while len(ports) < count:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(('127.0.0.1', port))
                ports.append(port)
            except OSError:
                pass
        port += 1
    return sorted(ports)

# We need 20 * 15 = 300 socks ports, and 20 control ports.
# Let's find 400 free ports starting from 30000.
free_ports = find_free_ports(30000, 400)

control_ports = free_ports[:20]
socks_ports = free_ports[20:320]

new_instances = "TOR_INSTANCES = [\n"
for i in range(20):
    dir_name = "tor" if i == 0 else f"tor{i+1}"
    data_name = "data" if i == 0 else f"data{i+1}"
    c_port = control_ports[i]
    s_ports = socks_ports[i*15 : (i+1)*15]
    new_instances += f'    {{"dir": "{dir_name}", "data": "{data_name}", "control": {c_port}, "socks": {s_ports}}},\n'
new_instances += "]"

with open(r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy\testtor.py", "r", encoding="utf-8") as f:
    content = f.read()

content = re.sub(r'TOR_INSTANCES\s*=\s*\[[\s\S]*?\]', new_instances, content)

with open(r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy\testtor.py", "w", encoding="utf-8") as f:
    f.write(content)

# Also regenerate torrc files immediately
import sys
# Update sys.modules to reload if necessary, or just extract from content
sys.path.insert(0, r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy")
import importlib
import testtor
importlib.reload(testtor)

from pathlib import Path
bundle_dir = Path(r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy\tor-expert-bundle-windows-x86_64-15.0.3")

for inst in testtor.TOR_INSTANCES:
    id_dir = bundle_dir / inst["dir"]
    id_dir.mkdir(exist_ok=True)
    
    torrc_path = id_dir / "torrc"
    torrc_content = ""
    for port in inst["socks"]:
        torrc_content += f"SocksPort {port}\n"
    torrc_content += f"ControlPort {inst['control']}\n"
    torrc_content += "CookieAuthentication 0\n"
    torrc_content += f"DataDirectory ../{inst['data']}\n"
    torrc_content += "MaxCircuitDirtiness 120\n"
    torrc_content += "MaxClientCircuitsPending 64\n"
    torrc_content += "CircuitBuildTimeout 30\n"
    torrc_content += "LearnCircuitBuildTimeout 0\n"
    
    with open(torrc_path, "w") as f:
        f.write(torrc_content)
    print(f"Updated {torrc_path}")

print("Dynamic port allocation complete!")
