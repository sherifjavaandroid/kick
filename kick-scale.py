import sys
import time
import random
import datetime
import threading
import asyncio
import json
import os
from pathlib import Path
from threading import Thread
from queue import Queue, Empty
from collections import defaultdict
import tls_client

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

try:
    import aiohttp
    from aiohttp_socks import ProxyConnector
    FULL_SUPPORT = True
except ImportError:
    FULL_SUPPORT = False

try:
    from fake_useragent import UserAgent
    _ua = UserAgent()
    UA_OK = True
except Exception:
    UA_OK = False
    _ua = None

CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"

CONNS_PER_PROXY = 8
TOKEN_POOL_MIN = 600
TOKEN_PRODUCERS = 200
RAMP_UP_SECONDS = 600
PROXY_ERROR_LIMIT = 8
PONG_TIMEOUT = 180

TLS_CLIENTS = [
    "chrome_120", "chrome_117", "chrome_112",
    "firefox_120", "firefox_117", "firefox_110",
    "safari_15_6_1", "safari_16_0",
    "opera_90",
]

UA_FALLBACK = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; rv:120.0) Gecko/20100101 Firefox/120.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
]

SCRIPT_DIR = Path(__file__).resolve().parent
PROXIES_FILE = SCRIPT_DIR / "proxies.txt"

channel = ""
channel_id = None
stream_id = None
stop = False
start_time = None
lock = threading.Lock()
connections = 0
ws_total_opened = 0
attempts = 0
pings = 0
heartbeats = 0
viewers = 0
baseline_viewers = None
last_check = 0
last_viewer_fetch_ok = False
ws_errors = 0
token_queue = Queue()
token_hits = 0
token_misses = 0
all_proxies = []
proxy_errors = defaultdict(int)
dead_proxies = set()


def random_ua():
    if UA_OK:
        try:
            return _ua.random
        except Exception:
            pass
    return random.choice(UA_FALLBACK)


def random_tls_client():
    return random.choice(TLS_CLIENTS)


def normalize_proxy(line):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "://" not in line:
        line = "socks5://" + line
    scheme = line.split("://", 1)[0].lower()
    if scheme not in ("socks5", "socks5h", "socks4", "http", "https"):
        return None
    return line


def load_proxies(path):
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                n = normalize_proxy(raw)
                if n:
                    out.append(n)
    except FileNotFoundError:
        return []
    seen = set()
    deduped = []
    for p in out:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    random.shuffle(deduped)
    return deduped


def pick_live_proxy():
    if not all_proxies:
        return None
    candidates = [p for p in all_proxies if p not in dead_proxies]
    if not candidates:
        dead_proxies.clear()
        candidates = list(all_proxies)
    return random.choice(candidates)


def mark_proxy_error(proxy):
    proxy_errors[proxy] += 1
    if proxy_errors[proxy] >= PROXY_ERROR_LIMIT:
        dead_proxies.add(proxy)


def reset_proxy(proxy):
    proxy_errors[proxy] = 0


def clean_channel_name(name):
    if "kick.com/" in name:
        ch = name.split("kick.com/", 1)[1].split("/")[0].split("?")[0]
        return ch.lower()
    return name.lower()


def make_session(proxy):
    s = tls_client.Session(client_identifier=random_tls_client(), random_tls_extension_order=True)
    s.proxies = {"http": proxy, "https": proxy}
    s.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "User-Agent": random_ua(),
    })
    return s


def _parse_channel_response(r):
    global channel_id, stream_id, baseline_viewers
    if r.status_code != 200:
        return False
    try:
        data = r.json()
    except Exception:
        return False
    channel_id = data.get("id")
    if data.get("livestream"):
        stream_id = data["livestream"].get("id")
        baseline_viewers = data["livestream"].get("viewer_count", 0)
    return channel_id is not None


def get_channel_info(name):
    url = f"https://kick.com/api/v2/channels/{name}"

    # First try: direct (no proxy). Channel metadata is public and Kick rarely blocks home IPs for one GET.
    try:
        s = tls_client.Session(client_identifier=random_tls_client(), random_tls_extension_order=True)
        s.headers.update({
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
            "User-Agent": random_ua(),
        })
        r = s.get(url, timeout_seconds=20)
        if r.status_code == 404:
            print(f"\033[31m[!] Channel '{name}' not found.\033[0m")
            return None
        if _parse_channel_response(r):
            print("[+] Channel resolved via direct connection.")
            return channel_id
    except Exception:
        pass

    # Fallback: try up to 80 random proxies.
    attempts_made = 0
    max_attempts = 80
    while attempts_made < max_attempts:
        proxy = pick_live_proxy()
        if not proxy:
            break
        attempts_made += 1
        try:
            s = make_session(proxy)
            r = s.get(url, timeout_seconds=12)
            if r.status_code == 404:
                print(f"\033[31m[!] Channel '{name}' not found.\033[0m")
                return None
            if _parse_channel_response(r):
                print(f"[+] Channel resolved after {attempts_made} proxy attempt(s).")
                return channel_id
            if r.status_code in (403, 429):
                mark_proxy_error(proxy)
        except Exception:
            mark_proxy_error(proxy)
        if attempts_made % 10 == 0:
            print(f"\r[*] Still resolving channel... {attempts_made}/{max_attempts} proxies tried", end="")
    print()
    return None


def fetch_token(proxy):
    try:
        s = make_session(proxy)
        s.get("https://kick.com", timeout_seconds=15)
        s.headers["X-CLIENT-TOKEN"] = CLIENT_TOKEN
        r = s.get("https://websockets.kick.com/viewer/v1/token", timeout_seconds=15)
        if r.status_code == 200:
            data = r.json()
            reset_proxy(proxy)
            return data.get("data", {}).get("token")
        if r.status_code in (403, 429):
            mark_proxy_error(proxy)
    except Exception:
        mark_proxy_error(proxy)
    return None


def token_producer():
    while not stop:
        try:
            if token_queue.qsize() < TOKEN_POOL_MIN:
                proxy = pick_live_proxy()
                if not proxy:
                    time.sleep(0.2)
                    continue
                token = fetch_token(proxy)
                if token:
                    token_queue.put((token, proxy))
            else:
                time.sleep(0.05)
        except Exception:
            pass


def get_token_from_pool():
    global token_hits, token_misses
    try:
        token, proxy = token_queue.get(timeout=0.1)
        with lock:
            token_hits += 1
        return token, proxy
    except Empty:
        with lock:
            token_misses += 1
        return None, None


def get_viewer_count():
    global viewers, last_check, last_viewer_fetch_ok
    if not stream_id:
        return 0
    url = f"https://kick.com/current-viewers?ids[]={stream_id}"

    # Try direct first (just metadata, low frequency).
    try:
        s = tls_client.Session(client_identifier=random_tls_client(), random_tls_extension_order=True)
        s.headers.update({"Accept": "application/json", "User-Agent": random_ua()})
        r = s.get(url, timeout_seconds=12)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list) and data:
                viewers = data[0].get("viewers", viewers)
                last_check = time.time()
                last_viewer_fetch_ok = True
                return viewers
    except Exception:
        pass

    # Fallback through a couple of proxies.
    for _ in range(3):
        proxy = pick_live_proxy()
        if not proxy:
            break
        try:
            s = make_session(proxy)
            r = s.get(url, timeout_seconds=10)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list) and data:
                    viewers = data[0].get("viewers", viewers)
                    last_check = time.time()
                    last_viewer_fetch_ok = True
                    return viewers
        except Exception:
            mark_proxy_error(proxy)
    last_viewer_fetch_ok = False
    return viewers


def show_stats():
    print("\n\n\n\n\n\n\n")
    os.system('cls' if os.name == 'nt' else 'clear')
    while not stop:
        try:
            if time.time() - last_check >= 5:
                get_viewer_count()
            with lock:
                elapsed = datetime.datetime.now() - start_time if start_time else datetime.timedelta(0)
                duration = f"{int(elapsed.total_seconds())}s"
            live = len(all_proxies) - len(dead_proxies)
            delta_str = "?"
            ratio_str = "?"
            if last_viewer_fetch_ok and baseline_viewers is not None:
                delta = viewers - baseline_viewers
                delta_str = f"{delta:+d}"
                if connections > 0:
                    ratio_str = f"{delta / connections * 100:.1f}%"
            viewer_str = str(viewers) if last_viewer_fetch_ok else "?"
            print("\033[7A", end="")
            print(f"\033[2K\r[+] Proxies: \033[32m{live}\033[0m live / \033[31m{len(dead_proxies)}\033[0m dead / total {len(all_proxies)}")
            print(f"\033[2K\r[+] Conn(live): \033[32m{connections}\033[0m | WS opened total: \033[36m{ws_total_opened}\033[0m | Attempts: {attempts} | Errors: \033[31m{ws_errors}\033[0m")
            print(f"\033[2K\r[+] Pings: \033[32m{pings}\033[0m | Heartbeats: \033[32m{heartbeats}\033[0m | Time: \033[32m{duration}\033[0m")
            print(f"\033[2K\r[+] Viewers: \033[32m{viewer_str}\033[0m | Baseline: \033[33m{baseline_viewers if baseline_viewers is not None else '?'}\033[0m | Delta: \033[36m{delta_str}\033[0m")
            print(f"\033[2K\r[+] Conversion: \033[35m{ratio_str}\033[0m (delta per live connection)")
            print(f"\033[2K\r[+] TokenPool: \033[32m{token_queue.qsize()}\033[0m | Hits: \033[32m{token_hits}\033[0m | Miss: \033[31m{token_misses}\033[0m")
            print(f"\033[2K\r[+] Stream: \033[32m{stream_id or 'N/A'}\033[0m")
            sys.stdout.flush()
            time.sleep(1)
        except Exception:
            time.sleep(1)


async def ws_handler(session, token):
    global connections, ws_total_opened, pings, heartbeats, ws_errors
    connected = False
    ws = None
    try:
        url = f"wss://websockets.kick.com/viewer/v1/connect?token={token}"
        ws = await session.ws_connect(url, timeout=aiohttp.ClientTimeout(total=30))
        with lock:
            connections += 1
            ws_total_opened += 1
        connected = True

        subs = [{"event": "pusher:subscribe", "data": {"auth": "", "channel": f"channel.{channel_id}"}}]
        if stream_id:
            subs.append({"event": "pusher:subscribe", "data": {"auth": "", "channel": f"chatrooms.{channel_id}.v2"}})
        for s in subs:
            await ws.send_str(json.dumps(s))

        await ws.send_str(json.dumps({"type": "channel_handshake", "data": {"message": {"channelId": channel_id}}}))
        with lock:
            heartbeats += 1

        last_activity = time.time()
        last_ping = time.time() + random.uniform(0, 10)
        while not stop:
            try:
                now = time.time()
                if now - last_ping >= random.uniform(18, 28):
                    await ws.send_str(json.dumps({"event": "pusher:ping", "data": {}}))
                    with lock:
                        pings += 1
                    last_ping = now
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=5)
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        last_activity = time.time()
                    elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break
                except asyncio.TimeoutError:
                    pass
                if time.time() - last_activity > PONG_TIMEOUT:
                    break
            except Exception:
                break
    except Exception:
        with lock:
            ws_errors += 1
    finally:
        if ws and not ws.closed:
            try:
                await ws.close()
            except Exception:
                pass
        if connected:
            with lock:
                connections = max(0, connections - 1)


async def proxy_worker(proxy_url, target_count, ramp_delay):
    global attempts
    await asyncio.sleep(ramp_delay)
    try:
        connector = ProxyConnector.from_url(proxy_url, limit=target_count, limit_per_host=target_count)
    except Exception:
        mark_proxy_error(proxy_url)
        return

    try:
        async with aiohttp.ClientSession(connector=connector) as session:
            active = set()
            while not stop:
                if proxy_url in dead_proxies:
                    break
                active = {t for t in active if not t.done()}
                slots = target_count - len(active)
                if slots <= 0 or token_queue.qsize() < 20:
                    await asyncio.sleep(0.4)
                    continue
                batch = min(slots, 4)
                for _ in range(batch):
                    if stop:
                        break
                    token, _ = get_token_from_pool()
                    if not token:
                        break
                    with lock:
                        attempts += 1
                    active.add(asyncio.create_task(ws_handler(session, token)))
                    await asyncio.sleep(random.uniform(0.05, 0.2))
                await asyncio.sleep(random.uniform(0.3, 0.6))
    except Exception:
        pass


def proxy_thread(proxy_url, count, ramp_delay):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(proxy_worker(proxy_url, count, ramp_delay))
    except Exception:
        pass
    finally:
        try:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()


def run(channel_name, target_viewers):
    global channel, start_time, channel_id, stop
    channel = clean_channel_name(channel_name)
    start_time = datetime.datetime.now()

    print(f"[*] Resolving channel: {channel}")
    channel_id = get_channel_info(channel)
    if not channel_id:
        print("\033[31m[!] Could not resolve channel. Aborting.\033[0m")
        return
    print(f"[+] Channel ID: {channel_id} | Stream ID: {stream_id} | Baseline viewers: {baseline_viewers}")

    print(f"[*] Starting {TOKEN_PRODUCERS} token producers...")
    for _ in range(TOKEN_PRODUCERS):
        Thread(target=token_producer, daemon=True).start()

    print("[*] Filling token pool (need 150 to start)...")
    start_fill = time.time()
    while token_queue.qsize() < 150:
        time.sleep(0.5)
        print(f"\r[*] Tokens: {token_queue.qsize()}/150", end="")
        if time.time() - start_fill > 60:
            live = len(all_proxies) - len(dead_proxies)
            print(f"\n\033[33m[!] Token fill slow. Live proxies: {live}/{len(all_proxies)}. Continuing.\033[0m")
            break
    print(f"\n[+] Token pool ready: {token_queue.qsize()}")

    Thread(target=show_stats, daemon=True).start()

    proxies_to_use = list(all_proxies)
    conns_per = max(1, min(CONNS_PER_PROXY, (target_viewers // max(len(proxies_to_use), 1)) + 1))
    print(f"[*] Ramping up over {RAMP_UP_SECONDS}s with {conns_per} conn/proxy across {len(proxies_to_use)} proxies...")

    threads = []
    for i, proxy_url in enumerate(proxies_to_use):
        if stop:
            break
        delay = (i / max(len(proxies_to_use), 1)) * RAMP_UP_SECONDS
        t = Thread(target=proxy_thread, args=(proxy_url, conns_per, delay), daemon=True)
        threads.append(t)
        t.start()
        time.sleep(0.01)

    while not stop:
        time.sleep(60)
    for t in threads:
        t.join(timeout=1)


if __name__ == "__main__":
    try:
        os.system('cls' if os.name == 'nt' else 'clear')
        print("\033[94m" + "=" * 60)
        print("   KICK VIEWER BOT - SCALE EDITION (proxies.txt required)   ")
        print("=" * 60 + "\033[0m\n")

        if not FULL_SUPPORT:
            print("\033[31m[!] Missing libs. Run: pip install -r requirements.txt\033[0m")
            sys.exit(1)

        all_proxies = load_proxies(PROXIES_FILE)
        if not all_proxies:
            print(f"\033[31m[!] No proxies in {PROXIES_FILE}. This script requires proxies.txt — Tor cannot reach the target scale.\033[0m")
            print("    Each line: socks5://user:pass@host:port (or http://, or bare host:port).")
            sys.exit(1)

        print(f"\033[92m[+] Loaded {len(all_proxies)} proxies.\033[0m")

        try:
            target = int(input("Target viewer count (e.g. 5000): ").strip() or "1000")
        except ValueError:
            target = 1000

        needed_per_proxy = max(1, (target // len(all_proxies)) + 1)
        print(f"[*] Target {target} viewers across {len(all_proxies)} proxies = ~{needed_per_proxy} conn/proxy.")
        if needed_per_proxy > 20:
            print(f"\033[33m[!] WARNING: {needed_per_proxy} conn/proxy is very high for residential proxies — expect bans / filtering.\033[0m")
            print(f"\033[33m    Recommendation: load at least {target // 10} proxies for {target} viewers.\033[0m")

        channel_input = input("Target Channel Name or Link: ").strip()
        if not channel_input:
            print("\033[31m[!] No channel entered.\033[0m")
            sys.exit(1)

        run(channel_input, target)
    except KeyboardInterrupt:
        stop = True
        print("\n\n\033[33m[*] Shutting down...\033[0m")
        time.sleep(2)
        print("\033[92m[+] Goodbye.\033[0m")
        sys.exit(0)
    except Exception as e:
        print(f"\n\033[31m[!] ERROR: {e}\033[0m")
        stop = True
        sys.exit(1)
