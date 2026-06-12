import urllib.request
from pathlib import Path

SOURCES = [
    ("socks5", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt"),
    ("socks5", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt"),
    ("socks5", "https://raw.githubusercontent.com/hookzof/socks5_list/master/proxy.txt"),
    ("socks4", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks4.txt"),
    ("socks4", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks4.txt"),
    ("http",   "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"),
    ("http",   "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt"),
]

OUT = Path(__file__).parent / "proxies.txt"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="ignore")


def main():
    seen = set()
    out_lines = []
    counts = {}
    for scheme, url in SOURCES:
        try:
            text = fetch(url)
        except Exception as e:
            print(f"[!] {url} failed: {e}")
            continue
        added = 0
        for raw in text.splitlines():
            line = raw.strip()
            if not line or ":" not in line:
                continue
            host_port = line.split()[0]
            if host_port.count(":") != 1:
                continue
            entry = f"{scheme}://{host_port}"
            if entry in seen:
                continue
            seen.add(entry)
            out_lines.append(entry)
            added += 1
        counts[url] = added
        print(f"[+] {url} -> {added}")
    OUT.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"\n[+] Wrote {len(out_lines)} unique proxies to {OUT}")


if __name__ == "__main__":
    main()
