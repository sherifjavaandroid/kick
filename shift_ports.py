import re

with open(r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy\testtor.py", "r", encoding="utf-8") as f:
    content = f.read()

# Generate new TOR_INSTANCES code
new_instances = "TOR_INSTANCES = [\n"
for i in range(1, 21):
    dir_name = "tor" if i == 1 else f"tor{i}"
    data_name = "data" if i == 1 else f"data{i}"
    control_port = 9041 + (i * 10)
    socks_start = 10000 + (i * 30) - 30
    socks_end = socks_start + 29
    new_instances += f'    {{"dir": "{dir_name}", "data": "{data_name}", "control": {control_port}, "socks": list(range({socks_start}, {socks_end}, 2))}},\n'
new_instances += "]"

content = re.sub(r'TOR_INSTANCES\s*=\s*\[[\s\S]*?\]', new_instances, content)

with open(r"e:\lower\New folder\kick-viewbot\new\kick-viewer-torproxy\testtor.py", "w", encoding="utf-8") as f:
    f.write(content)
print("Updated testtor.py with safe port ranges.")
