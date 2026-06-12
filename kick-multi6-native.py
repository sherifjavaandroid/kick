import sys
import time
import random
import datetime
import threading
import asyncio
import json
import os
import shutil
import subprocess
import signal
import socket
from pathlib import Path
from threading import Thread
from queue import Queue, Empty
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
    from stem.control import Controller
    STEM_OK = True
except ImportError:
    STEM_OK = False

CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"
CONNS_PER_PORT = 120
BASE_TOKEN_POOL_SIZE = 500
BASE_INITIAL_POOL_WAIT = 150
BASE_TOKEN_PRODUCERS = 90          # raised: more producers = fuller pool
TOKEN_POOL_SIZE = 500
INITIAL_POOL_WAIT = 150
TOKEN_PRODUCERS = 90
PONG_TIMEOUT = 180
TOKEN_TTL = 55                     # tokens expire server-side; discard after 55s

SCRIPT_DIR = Path(__file__).resolve().parent
BUNDLE_DIR = SCRIPT_DIR / "tor-expert-bundle-windows-x86_64-15.0.3"
TOR_EXE = BUNDLE_DIR / "tor" / "tor.exe"
PROXIES_FILE = SCRIPT_DIR / "proxies.txt"

TOR_INSTANCES = [
    {"dir": "tor",   "data": "data",   "control": 9051, "socks": list(range(9050, 9079, 2))},
    {"dir": "tor2",  "data": "data2",  "control": 9501, "socks": list(range(9500, 9529, 2))},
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

channel = ""
channel_id = None
stream_id = None
stop = False
start_time = None
lock = threading.Lock()
connections = 0
attempts = 0
pings = 0
heartbeats = 0
viewers = 0
last_check = 0
ws_errors = 0
token_queue = Queue()
token_hits = 0
token_misses = 0
all_proxies = []
tor_processes = []
proxy_mode = "tor"  # "tor" or "external"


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


def load_proxies_from_file(path):
    proxies = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                normalized = normalize_proxy(raw)
                if normalized:
                    proxies.append(normalized)
    except FileNotFoundError:
        return []
    except Exception as e:
        print(f"\033[31m[!] Failed reading {path}: {e}\033[0m")
        return []
    seen = set()
    deduped = []
    for p in proxies:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    return deduped


def calculate_token_settings(num_instances):
    global TOKEN_POOL_SIZE, INITIAL_POOL_WAIT, TOKEN_PRODUCERS
    if num_instances <= 15:
        TOKEN_POOL_SIZE = BASE_TOKEN_POOL_SIZE
        INITIAL_POOL_WAIT = BASE_INITIAL_POOL_WAIT
        TOKEN_PRODUCERS = BASE_TOKEN_PRODUCERS
    else:
        extra = num_instances - 15
        TOKEN_POOL_SIZE = BASE_TOKEN_POOL_SIZE + (extra * 50)
        INITIAL_POOL_WAIT = BASE_INITIAL_POOL_WAIT + (extra * 20)
        # More aggressive scaling: 8 extra producers per additional instance
        TOKEN_PRODUCERS = BASE_TOKEN_PRODUCERS + (extra * 8)


def reset_data_dirs(instances):
    for inst in instances:
        data_path = BUNDLE_DIR / inst["data"]
        if data_path.exists():
            shutil.rmtree(data_path, ignore_errors=True)
        data_path.mkdir(parents=True, exist_ok=True)


def is_port_free(port):
    """Return True if nobody is bound to 127.0.0.1:<port>."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def kill_existing_tor():
    """Kill any tor.exe processes. Does NOT sleep — call wait_for_ports_free() after."""
    if sys.platform != "win32":
        return
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq tor.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=10
        )
        if "tor.exe" in result.stdout:
            subprocess.run(["taskkill", "/F", "/IM", "tor.exe"],
                           capture_output=True, timeout=10)
            print("\033[33m[*] Killed existing tor.exe processes.\033[0m")
    except Exception:
        pass


def wait_for_ports_free(instances, max_wait=30):
    """Poll until control port + first SOCKS port of every instance are free.
    This is the reliable replacement for a fixed sleep after taskkill."""
    # Collect ports to check: control port + first SOCKS port per instance
    check = [(inst["control"], inst["socks"][0] if inst["socks"] else None)
             for inst in instances]
    deadline = time.time() + max_wait
    dots = 0
    print("[*] Waiting for ports to be released", end="", flush=True)
    while time.time() < deadline:
        busy = []
        for ctrl, socks0 in check:
            if not is_port_free(ctrl):
                busy.append(ctrl)
            elif socks0 and not is_port_free(socks0):
                busy.append(socks0)
        if not busy:
            print(" OK")
            return
        time.sleep(0.5)
        dots += 1
        if dots % 4 == 0:
            print(".", end="", flush=True)
    # Timeout — report what's still busy but continue anyway
    still_busy = []
    for ctrl, socks0 in check:
        if not is_port_free(ctrl):
            still_busy.append(ctrl)
        elif socks0 and not is_port_free(socks0):
            still_busy.append(socks0)
    print(f"\n\033[33m[!] {max_wait}s elapsed; ports still busy: {still_busy} — continuing anyway.\033[0m")


def start_tor_instances(instances):
    """Start Tor instances. Returns a set of control ports that were launched."""
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000  # CREATE_NO_WINDOW

    launched = set()
    for inst in instances:
        torrc = BUNDLE_DIR / inst["dir"] / "torrc"
        if not torrc.exists():
            print(f"\033[31m[!] Missing torrc: {torrc}\033[0m")
            continue
        proc = subprocess.Popen(
            [str(TOR_EXE), "-f", str(torrc)],
            cwd=str(BUNDLE_DIR / "tor"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        tor_processes.append(proc)
        launched.add(inst["control"])
    return launched


def wait_for_bootstrap(instances, timeout=120):
    """Wait for Tor instances to bootstrap. Returns set of ready control ports."""
    if not STEM_OK:
        print("\033[33m[!] stem not installed; sleeping 60s as a fallback.\033[0m")
        time.sleep(60)
        # assume all passed instances are ready
        return {inst["control"] for inst in instances}

    start = time.time()
    ready = set()
    bar_width = 20
    total = len(instances)
    print("\n" * (total + 2))

    last_ready_count = 0
    last_progress_time = time.time()

    while time.time() - start < timeout:
        statuses = []
        for inst in instances:
            port = inst["control"]
            progress = 0
            try:
                with Controller.from_port(port=port) as ctrl:
                    ctrl.authenticate()
                    info = ctrl.get_info("status/bootstrap-phase")
                    if "PROGRESS=" in info:
                        progress = int(info.split("PROGRESS=")[1].split(" ")[0])
            except Exception:
                progress = 0
            statuses.append(progress)
            if progress == 100:
                ready.add(port)

        if len(ready) > last_ready_count:
            last_ready_count = len(ready)
            last_progress_time = time.time()

        print(f"\033[{total + 2}A", end="")
        print(f"\033[2K\r[*] Bootstrap ({len(ready)}/{total} ready, {int(time.time() - start)}s)")
        for i, (inst, progress) in enumerate(zip(instances, statuses)):
            filled = int(bar_width * progress / 100)
            bar = "#" * filled + "." * (bar_width - filled)
            mark = "\033[32mOK\033[0m" if progress == 100 else "\033[33m..\033[0m"
            print(f"\033[2K\r  Tor {i+1:2d} (:{inst['control']}) [{bar}] {progress:3d}% {mark}")
        print("\033[2K\r")
        sys.stdout.flush()

        if len(ready) == total:
            print(f"\033[92m[+] All {total} Tor instances are ready!\033[0m")
            return ready

        # Early exit: ≥ N-1 ready AND no new progress for 35s
        stalled = time.time() - last_progress_time
        if len(ready) >= total - 1 and stalled >= 35:
            stuck = [inst for inst in instances if inst["control"] not in ready]
            stuck_ports = ", ".join(str(i["control"]) for i in stuck)
            print(f"\033[33m[!] Early exit: {len(ready)}/{total} ready. "
                  f"Instance(s) on port(s) {stuck_ports} appear dead — skipping.\033[0m")
            return ready

        time.sleep(2)

    print(f"\033[33m[!] Timeout: only {len(ready)}/{total} Tor instances ready. Continuing with what's available.\033[0m")
    return ready


def cleanup_tor():
    for proc in tor_processes:
        try:
            proc.terminate()
        except Exception:
            pass
    deadline = time.time() + 5
    for proc in tor_processes:
        try:
            remaining = max(0.0, deadline - time.time())
            proc.wait(timeout=remaining)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def get_random_proxy():
    if all_proxies:
        return random.choice(all_proxies)
    return "socks5://127.0.0.1:9050"


def get_proxy_dict(proxy=None):
    p = proxy or get_random_proxy()
    return {"http": p, "https": p}


def clean_channel_name(name):
    if "kick.com/" in name:
        parts = name.split("kick.com/")
        ch = parts[1].split("/")[0].split("?")[0]
        return ch.lower()
    return name.lower()


def _try_channel_request(session, name):
    global channel_id, stream_id
    response = session.get(f'https://kick.com/api/v2/channels/{name}', timeout_seconds=20)
    if response.status_code == 200:
        data = response.json()
        channel_id = data.get("id")
        if 'livestream' in data and data['livestream']:
            stream_id = data['livestream'].get('id')
        else:
            print(f"\n\033[33m[!] Channel ({name}) is OFFLINE or stream_id missing. Bot will run but viewers might not increase.\033[0m")
        return channel_id
    if response.status_code == 404:
        print(f"\n\033[31m[!] ERROR: Channel '{name}' not found.\033[0m")
        return "NOT_FOUND"
    return None


def get_channel_info(name):
    # Direct attempt (no proxy) — channel metadata is public and one GET is fine.
    try:
        s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
        s.headers.update({'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0'})
        result = _try_channel_request(s, name)
        if result == "NOT_FOUND":
            return None
        if result:
            print("[+] Channel resolved via direct connection.")
            return result
    except Exception:
        pass

    if not all_proxies:
        print("\n\033[31m[!] No proxies available and direct failed.\033[0m")
        return None

    # Fallback: try up to 80 random proxies.
    for attempt in range(1, 81):
        proxy = get_random_proxy()
        try:
            s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
            s.proxies = {"http": proxy, "https": proxy}
            s.headers.update({'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0'})
            result = _try_channel_request(s, name)
            if result == "NOT_FOUND":
                return None
            if result:
                print(f"\n[+] Channel resolved after {attempt} proxy attempt(s).")
                return result
        except Exception:
            pass
        if attempt % 10 == 0:
            print(f"\r[*] Resolving channel... tried {attempt}/80 proxies", end="")
    print(f"\n\033[31m[!] Failed to resolve channel after 80 proxy attempts.\033[0m")
    return None


def fetch_token(proxy=None):
    try:
        s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
        if all_proxies:
            s.proxies = get_proxy_dict(proxy)
        s.headers.update({
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0',
        })
        s.get("https://kick.com", timeout_seconds=20)
        s.headers["X-CLIENT-TOKEN"] = CLIENT_TOKEN
        response = s.get('https://websockets.kick.com/viewer/v1/token', timeout_seconds=20)
        if response.status_code == 200:
            data = response.json()
            token = data.get("data", {}).get("token")
            if token:
                return token, time.time()   # return token WITH its fetch timestamp
    except Exception:
        pass
    return None, None


def _purge_stale_tokens():
    """Drain and re-queue only fresh tokens; discard expired ones."""
    fresh = []
    now = time.time()
    while True:
        try:
            item = token_queue.get_nowait()
            # Support both old (token, proxy) and new (token, ts, proxy) tuples
            if len(item) == 3:
                tok, ts, prx = item
            else:
                tok, prx = item
                ts = now   # assume fresh if no timestamp
            if now - ts < TOKEN_TTL:
                fresh.append((tok, ts, prx))
        except Empty:
            break
    for item in fresh:
        token_queue.put(item)


def token_producer():
    global stop
    while not stop:
        try:
            if token_queue.qsize() < TOKEN_POOL_SIZE:
                proxy = get_random_proxy()
                token, ts = fetch_token(proxy)
                if token:
                    token_queue.put((token, ts, proxy))
            else:
                time.sleep(0.05)
        except Exception:
            pass


def get_token_from_pool():
    """Get a fresh (non-expired) token. Discard stale ones silently."""
    global token_hits, token_misses
    now = time.time()
    checked = 0
    max_check = 30   # avoid infinite loop if pool is all-stale
    while checked < max_check:
        try:
            item = token_queue.get(timeout=0.1)
        except Empty:
            with lock:
                token_misses += 1
            return None, None
        checked += 1
        if len(item) == 3:
            token, ts, proxy = item
        else:
            token, proxy = item
            ts = now   # no timestamp → treat as fresh
        if now - ts < TOKEN_TTL:
            with lock:
                token_hits += 1
            return token, proxy
        # token is stale — discard silently and try next
    with lock:
        token_misses += 1
    return None, None


def get_viewer_count():
    global viewers, last_check
    if not stream_id:
        return 0
    try:
        s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
        if all_proxies:
            s.proxies = get_proxy_dict()
        s.headers.update({'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 Chrome/120.0.0.0'})
        response = s.get(f"https://kick.com/current-viewers?ids[]={stream_id}", timeout_seconds=15)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, list) and len(data) > 0:
                viewers = data[0].get('viewers', 0)
                last_check = time.time()
    except Exception:
        pass
    return viewers


def show_stats():
    global stop
    print("\n\n\n\n\n\n")
    os.system('cls' if os.name == 'nt' else 'clear')
    while not stop:
        try:
            if time.time() - last_check >= 5:
                get_viewer_count()
            with lock:
                elapsed = datetime.datetime.now() - start_time if start_time else datetime.timedelta(0)
                duration = f"{int(elapsed.total_seconds())}s"
            print("\033[6A", end="")
            print(f"\033[2K\r[+] Mode: \033[32m{proxy_mode}\033[0m | Proxies: \033[32m{len(all_proxies)}\033[0m")
            print(f"\033[2K\r[+] Conn: \033[32m{connections}\033[0m | Attempts: \033[32m{attempts}\033[0m")
            print(f"\033[2K\r[+] Pings: \033[32m{pings}\033[0m | Heartbeats: \033[32m{heartbeats}\033[0m | Time: \033[32m{duration}\033[0m")
            print(f"\033[2K\r[+] Viewers: \033[32m{viewers}\033[0m | Stream: \033[32m{stream_id or 'N/A'}\033[0m")
            print(f"\033[2K\r[+] Errors: \033[31m{ws_errors}\033[0m")
            print(f"\033[2K\r[+] TokenPool: \033[32m{token_queue.qsize()}\033[0m | Hits: \033[32m{token_hits}\033[0m | Miss: \033[31m{token_misses}\033[0m")
            sys.stdout.flush()
            time.sleep(1)
        except Exception:
            time.sleep(1)


async def ws_handler(session, token):
    global connections, pings, heartbeats, ws_errors, stop
    connected = False
    ws = None
    try:
        url = f"wss://websockets.kick.com/viewer/v1/connect?token={token}"
        ws = await session.ws_connect(url, timeout=aiohttp.ClientTimeout(total=30))
        with lock:
            connections += 1
        connected = True

        subscribe = {"event": "pusher:subscribe", "data": {"auth": "", "channel": f"channel.{channel_id}"}}
        await ws.send_str(json.dumps(subscribe))

        if stream_id:
            chatroom_sub = {"event": "pusher:subscribe", "data": {"auth": "", "channel": f"chatrooms.{channel_id}.v2"}}
            await ws.send_str(json.dumps(chatroom_sub))

        handshake = {"type": "channel_handshake", "data": {"message": {"channelId": channel_id}}}
        await ws.send_str(json.dumps(handshake))
        with lock:
            heartbeats += 1

        last_activity = time.time()
        last_ping = 0
        while not stop:
            try:
                now = time.time()
                if now - last_ping >= 20:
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


async def run_port_pool(proxy_url, target_count):
    global stop, attempts
    try:
        connector = ProxyConnector.from_url(proxy_url, limit=target_count, limit_per_host=target_count)
    except Exception:
        return

    try:
        async with aiohttp.ClientSession(connector=connector) as session:
            active_tasks = set()

            while not stop:
                done = {t for t in active_tasks if t.done()}
                active_tasks -= done

                slots = target_count - len(active_tasks)
                pool_size = token_queue.qsize()

                # Lowered threshold: 5 (was 20). Pool was perpetually at 19 → all
                # workers stalled. Now workers proceed as long as any tokens exist.
                if pool_size < 5:
                    await asyncio.sleep(0.3)
                    continue

                batch_size = min(slots, 10) if pool_size > 100 else min(slots, 5) if pool_size > 30 else min(slots, 2)

                for _ in range(batch_size):
                    if stop:
                        break
                    token, _ = get_token_from_pool()
                    if not token:
                        break
                    with lock:
                        attempts += 1
                    task = asyncio.create_task(ws_handler(session, token))
                    active_tasks.add(task)
                    await asyncio.sleep(0.05)

                await asyncio.sleep(0.3)
    except Exception:
        pass


def port_worker(proxy_url, count):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run_port_pool(proxy_url, count))
    except Exception:
        pass
    finally:
        try:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()


def run(channel_name):
    global channel, start_time, channel_id, stop
    channel = clean_channel_name(channel_name)
    start_time = datetime.datetime.now()

    print(f"[*] Getting channel info for: {channel}")
    channel_id = get_channel_info(channel)
    if channel_id:
        print(f"[+] Channel ID: {channel_id}")
    if stream_id:
        print(f"[+] Stream ID: {stream_id}")

    print("[*] Starting token producers...")
    for _ in range(TOKEN_PRODUCERS):
        Thread(target=token_producer, daemon=True).start()
    print("[*] Filling token pool...")

    start_fill = time.time()
    while token_queue.qsize() < INITIAL_POOL_WAIT:
        time.sleep(0.3)
        print(f"\r[*] Tokens: {token_queue.qsize()}/{INITIAL_POOL_WAIT}", end="")
        if time.time() - start_fill > 30 and token_queue.qsize() < 10:
            print(f"\n[DEBUG] WARNING: Only {token_queue.qsize()} tokens in 30s — Tor circuits may be slow.")

    print(f"\n[+] Token pool ready: {token_queue.qsize()}")

    Thread(target=show_stats, daemon=True).start()

    threads = []
    for proxy_url in all_proxies:
        if stop:
            break
        t = Thread(target=port_worker, args=(proxy_url, CONNS_PER_PORT), daemon=True)
        threads.append(t)
        t.start()
        time.sleep(0.02)

    while not stop:
        time.sleep(60)

    for t in threads:
        t.join(timeout=1)


if __name__ == "__main__":
    try:
        os.system('cls' if os.name == 'nt' else 'clear')
        print("\033[94m" + "=" * 56)
        print("   KICK VIEWER BOT - NATIVE (Tor or proxies.txt)   ")
        print("=" * 56 + "\033[0m\n")

        if not FULL_SUPPORT:
            print("\033[31m[!] Missing libraries. Run: pip install -r requirements.txt\033[0m")
            sys.exit(1)

        file_proxies = load_proxies_from_file(PROXIES_FILE)

        if file_proxies:
            proxy_mode = "external"
            all_proxies.extend(file_proxies)
            print(f"\033[92m[+] Loaded {len(all_proxies)} proxies from {PROXIES_FILE.name} (Tor disabled).\033[0m")
            calculate_token_settings(max(len(all_proxies) // 15, 1))
        else:
            proxy_mode = "tor"
            if PROXIES_FILE.exists():
                print(f"\033[33m[!] {PROXIES_FILE.name} exists but no valid entries; falling back to Tor.\033[0m")
            else:
                print(f"\033[33m[*] No {PROXIES_FILE.name} found; using bundled Tor instances.\033[0m")
            if not STEM_OK:
                print("\033[33m[!] stem not installed. Recommend: pip install stem\033[0m")
            if not TOR_EXE.exists():
                print(f"\033[31m[!] tor.exe not found at {TOR_EXE}\033[0m")
                sys.exit(1)

            print("[*] Killing any existing Tor processes...")
            kill_existing_tor()
            wait_for_ports_free(TOR_INSTANCES, max_wait=30)
            print("[*] Resetting Tor data directories...")
            reset_data_dirs(TOR_INSTANCES)

            print(f"[*] Launching {len(TOR_INSTANCES)} Tor instances ({sum(len(i['socks']) for i in TOR_INSTANCES)} SOCKS ports total)...")
            launched_ports = start_tor_instances(TOR_INSTANCES)

            # Only bootstrap-check instances that were actually launched
            launched_instances = [i for i in TOR_INSTANCES if i["control"] in launched_ports]
            ready_ports = wait_for_bootstrap(launched_instances, timeout=120)

            # Only add SOCKS proxies for instances that fully bootstrapped.
            # Dead instances' ports are excluded to prevent WS connection errors.
            ready_instances = [i for i in TOR_INSTANCES if i["control"] in ready_ports]
            for inst in ready_instances:
                for port in inst["socks"]:
                    all_proxies.append(f"socks5://127.0.0.1:{port}")

            skipped = len(TOR_INSTANCES) - len(ready_instances)
            if skipped:
                print(f"\033[33m[!] {skipped} instance(s) skipped — their SOCKS ports excluded from proxy list.\033[0m")

            calculate_token_settings(len(ready_instances))

        print(f"\n\033[92m[+] {len(all_proxies)} proxies ready (mode: {proxy_mode}).\033[0m\n")

        channel_input = input("Target Channel Name or Link: ").strip()
        if not channel_input:
            print("\033[31m[!] No channel entered.\033[0m")
            cleanup_tor()
            sys.exit(1)

        run(channel_input)
    except KeyboardInterrupt:
        stop = True
        print("\n\n\033[33m[*] Shutting down...\033[0m")
        cleanup_tor()
        print("\033[92m[+] Cleanup complete. Goodbye!\033[0m")
        sys.exit(0)
    except Exception as e:
        print(f"\n\033[31m[!] UNEXPECTED ERROR: {e}\033[0m")
        stop = True
        cleanup_tor()
        sys.exit(1)
