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
# Increased Token Settings
BASE_TOKEN_POOL_SIZE = 1000
BASE_INITIAL_POOL_WAIT = 300
BASE_TOKEN_PRODUCERS = 100
TOKEN_POOL_SIZE = 1000
INITIAL_POOL_WAIT = 300
TOKEN_PRODUCERS = 100
PONG_TIMEOUT = 180

SCRIPT_DIR = Path(__file__).resolve().parent
BUNDLE_DIR = SCRIPT_DIR / "tor-expert-bundle-windows-x86_64-15.0.3"
TOR_EXE = BUNDLE_DIR / "tor" / "tor.exe"
PROXIES_FILE = SCRIPT_DIR / "proxies.txt"

# 20 Tor Instances
TOR_INSTANCES = [
    {"dir": "tor", "data": "data", "control": 30000, "socks": [30020, 30021, 30022, 30023, 30024, 30025, 30026, 30027, 30028, 30029, 30030, 30031, 30032, 30033, 30034]},
    {"dir": "tor2", "data": "data2", "control": 30001, "socks": [30035, 30036, 30037, 30038, 30039, 30040, 30041, 30042, 30043, 30044, 30045, 30046, 30047, 30048, 30049]},
    {"dir": "tor3", "data": "data3", "control": 30002, "socks": [30050, 30051, 30052, 30053, 30054, 30055, 30056, 30057, 30058, 30059, 30060, 30061, 30062, 30063, 30064]},
    {"dir": "tor4", "data": "data4", "control": 30003, "socks": [30065, 30066, 30067, 30068, 30069, 30070, 30071, 30072, 30073, 30074, 30075, 30076, 30077, 30078, 30079]},
    {"dir": "tor5", "data": "data5", "control": 30004, "socks": [30080, 30081, 30082, 30083, 30084, 30085, 30086, 30087, 30088, 30089, 30090, 30091, 30092, 30093, 30094]},
    {"dir": "tor6", "data": "data6", "control": 30005, "socks": [30095, 30096, 30097, 30098, 30099, 30100, 30101, 30102, 30103, 30104, 30105, 30106, 30107, 30108, 30109]},
    {"dir": "tor7", "data": "data7", "control": 30006, "socks": [30110, 30111, 30112, 30113, 30114, 30115, 30116, 30117, 30118, 30119, 30120, 30121, 30122, 30123, 30124]},
    {"dir": "tor8", "data": "data8", "control": 30007, "socks": [30125, 30126, 30127, 30128, 30129, 30130, 30131, 30132, 30133, 30134, 30135, 30136, 30137, 30138, 30139]},
    {"dir": "tor9", "data": "data9", "control": 30008, "socks": [30140, 30141, 30142, 30143, 30144, 30145, 30146, 30147, 30148, 30149, 30150, 30151, 30152, 30153, 30154]},
    {"dir": "tor10", "data": "data10", "control": 30009, "socks": [30155, 30156, 30157, 30158, 30159, 30160, 30161, 30162, 30163, 30164, 30165, 30166, 30167, 30168, 30169]},
    {"dir": "tor11", "data": "data11", "control": 30010, "socks": [30170, 30171, 30172, 30173, 30174, 30175, 30176, 30177, 30178, 30179, 30180, 30181, 30182, 30183, 30184]},
    {"dir": "tor12", "data": "data12", "control": 30011, "socks": [30185, 30186, 30187, 30188, 30189, 30190, 30191, 30192, 30193, 30194, 30195, 30196, 30197, 30198, 30199]},
    {"dir": "tor13", "data": "data13", "control": 30012, "socks": [30200, 30201, 30202, 30203, 30204, 30205, 30206, 30207, 30208, 30209, 30210, 30211, 30212, 30213, 30214]},
    {"dir": "tor14", "data": "data14", "control": 30013, "socks": [30215, 30216, 30217, 30218, 30219, 30220, 30221, 30222, 30223, 30224, 30225, 30226, 30227, 30228, 30229]},
    {"dir": "tor15", "data": "data15", "control": 30014, "socks": [30230, 30231, 30232, 30233, 30234, 30235, 30236, 30237, 30238, 30239, 30240, 30241, 30242, 30243, 30244]},
    {"dir": "tor16", "data": "data16", "control": 30015, "socks": [30245, 30246, 30247, 30248, 30249, 30250, 30251, 30252, 30253, 30254, 30255, 30256, 30257, 30258, 30259]},
    {"dir": "tor17", "data": "data17", "control": 30016, "socks": [30260, 30261, 30262, 30263, 30264, 30265, 30266, 30267, 30268, 30269, 30270, 30271, 30272, 30273, 30274]},
    {"dir": "tor18", "data": "data18", "control": 30017, "socks": [30275, 30276, 30277, 30278, 30279, 30280, 30281, 30282, 30283, 30284, 30285, 30286, 30287, 30288, 30289]},
    {"dir": "tor19", "data": "data19", "control": 30018, "socks": [30290, 30291, 30292, 30293, 30294, 30295, 30296, 30297, 30298, 30299, 30300, 30301, 30302, 30303, 30304]},
    {"dir": "tor20", "data": "data20", "control": 30019, "socks": [30305, 30306, 30307, 30308, 30309, 30310, 30311, 30312, 30313, 30314, 30315, 30316, 30317, 30318, 30319]},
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
proxy_mode = "tor"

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
    if num_instances <= 20:
        TOKEN_POOL_SIZE = BASE_TOKEN_POOL_SIZE
        INITIAL_POOL_WAIT = BASE_INITIAL_POOL_WAIT
        TOKEN_PRODUCERS = BASE_TOKEN_PRODUCERS
    else:
        extra = num_instances - 20
        TOKEN_POOL_SIZE = BASE_TOKEN_POOL_SIZE + (extra * 50)
        INITIAL_POOL_WAIT = BASE_INITIAL_POOL_WAIT + (extra * 20)
        TOKEN_PRODUCERS = BASE_TOKEN_PRODUCERS + (extra * 5)

def reset_data_dirs(instances):
    for inst in instances:
        data_path = BUNDLE_DIR / inst["data"]
        if data_path.exists():
            shutil.rmtree(data_path, ignore_errors=True)
        data_path.mkdir(parents=True, exist_ok=True)

def start_tor_instances(instances):
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000 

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

def wait_for_bootstrap(instances, timeout=180):
    if not STEM_OK:
        print("\033[33m[!] stem not installed; sleeping 60s as a fallback.\033[0m")
        time.sleep(60)
        return

    start = time.time()
    ready = set()
    bar_width = 20
    total = len(instances)
    print("\n" * (total + 2))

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
            return
        time.sleep(2)

    print(f"\033[33m[!] Timeout: only {len(ready)}/{total} Tor instances ready. Continuing with what's available.\033[0m")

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
            print(f"\n\033[33m[!] Channel ({name}) is OFFLINE or stream_id missing.\033[0m")
        return channel_id
    if response.status_code == 404:
        print(f"\n\033[31m[!] ERROR: Channel '{name}' not found.\033[0m")
        return "NOT_FOUND"
    return None

def get_channel_info(name):
    try:
        s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
        s.headers.update({'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0'})
        result = _try_channel_request(s, name)
        if result == "NOT_FOUND": return None
        if result: return result
    except Exception: pass

    if not all_proxies: return None

    for attempt in range(1, 81):
        proxy = get_random_proxy()
        try:
            s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
            s.proxies = {"http": proxy, "https": proxy}
            s.headers.update({'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 Chrome/120.0.0.0'})
            result = _try_channel_request(s, name)
            if result == "NOT_FOUND": return None
            if result: return result
        except Exception: pass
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
            return data.get("data", {}).get("token")
    except Exception: pass
    return None

def token_producer():
    global stop
    while not stop:
        try:
            if token_queue.qsize() < TOKEN_POOL_SIZE:
                proxy = get_random_proxy()
                token = fetch_token(proxy)
                if token:
                    token_queue.put((token, proxy))
            else:
                time.sleep(0.05)
        except Exception: pass

def get_token_from_pool():
    global token_hits, token_misses
    try:
        token, proxy = token_queue.get(timeout=0.1)
        with lock: token_hits += 1
        return token, proxy
    except Empty:
        with lock: token_misses += 1
        return None, None

def get_viewer_count():
    global viewers, last_check
    if not stream_id: return 0
    try:
        s = tls_client.Session(client_identifier="chrome_120", random_tls_extension_order=True)
        if all_proxies: s.proxies = get_proxy_dict()
        s.headers.update({'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 Chrome/120.0.0.0'})
        response = s.get(f"https://kick.com/current-viewers?ids[]={stream_id}", timeout_seconds=15)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, list) and len(data) > 0:
                viewers = data[0].get('viewers', 0)
                last_check = time.time()
    except Exception: pass
    return viewers

def show_stats():
    global stop
    print("\n\n\n\n\n\n")
    os.system('cls' if os.name == 'nt' else 'clear')
    while not stop:
        try:
            if time.time() - last_check >= 5: get_viewer_count()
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
        except Exception: time.sleep(1)

async def ws_handler(session, token):
    global connections, pings, heartbeats, ws_errors, stop
    connected = False
    ws = None
    try:
        url = f"wss://websockets.kick.com/viewer/v1/connect?token={token}"
        ws = await session.ws_connect(url, timeout=aiohttp.ClientTimeout(total=30))
        with lock: connections += 1
        connected = True
        await ws.send_str(json.dumps({"event": "pusher:subscribe", "data": {"auth": "", "channel": f"channel.{channel_id}"}}))
        if stream_id:
            await ws.send_str(json.dumps({"event": "pusher:subscribe", "data": {"auth": "", "channel": f"chatrooms.{channel_id}.v2"}}))
        await ws.send_str(json.dumps({"type": "channel_handshake", "data": {"message": {"channelId": channel_id}}}))
        with lock: heartbeats += 1
        last_activity = time.time()
        last_ping = 0
        while not stop:
            try:
                now = time.time()
                if now - last_ping >= 20:
                    await ws.send_str(json.dumps({"event": "pusher:ping", "data": {}}))
                    with lock: pings += 1
                    last_ping = now
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=5)
                    if msg.type == aiohttp.WSMsgType.TEXT: last_activity = time.time()
                    elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR): break
                except asyncio.TimeoutError: pass
                if time.time() - last_activity > PONG_TIMEOUT: break
            except Exception: break
    except Exception:
        with lock: ws_errors += 1
    finally:
        if ws and not ws.closed:
            try: await ws.close()
            except Exception: pass
        if connected:
            with lock: connections = max(0, connections - 1)

async def run_port_pool(proxy_url, target_count):
    global stop, attempts
    try:
        connector = ProxyConnector.from_url(proxy_url, limit=target_count, limit_per_host=target_count)
        async with aiohttp.ClientSession(connector=connector) as session:
            active_tasks = set()
            while not stop:
                done = {t for t in active_tasks if t.done()}
                active_tasks -= done
                slots = target_count - len(active_tasks)
                pool_size = token_queue.qsize()
                if pool_size < 20:
                    await asyncio.sleep(0.5)
                    continue
                batch_size = min(slots, 10) if pool_size > 100 else min(slots, 5) if pool_size > 30 else min(slots, 2)
                for _ in range(batch_size):
                    if stop: break
                    token, _ = get_token_from_pool()
                    if not token: break
                    with lock: attempts += 1
                    task = asyncio.create_task(ws_handler(session, token))
                    active_tasks.add(task)
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.3)
    except Exception: pass

def port_worker(proxy_url, count):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try: loop.run_until_complete(run_port_pool(proxy_url, count))
    except Exception: pass
    finally:
        try:
            pending = asyncio.all_tasks(loop)
            for task in pending: task.cancel()
            if pending: loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception: pass
        loop.close()

def run(channel_name):
    global channel, start_time, channel_id, stop
    channel = clean_channel_name(channel_name)
    start_time = datetime.datetime.now()
    channel_id = get_channel_info(channel)
    for _ in range(TOKEN_PRODUCERS):
        Thread(target=token_producer, daemon=True).start()
    while token_queue.qsize() < INITIAL_POOL_WAIT:
        time.sleep(0.3)
        print(f"\r[*] Tokens: {token_queue.qsize()}/{INITIAL_POOL_WAIT}", end="")
    Thread(target=show_stats, daemon=True).start()
    threads = []
    for proxy_url in all_proxies:
        if stop: break
        t = Thread(target=port_worker, args=(proxy_url, CONNS_PER_PORT), daemon=True)
        threads.append(t)
        t.start()
        time.sleep(0.02)
    while not stop: time.sleep(60)

if __name__ == "__main__":
    try:
        os.system('cls' if os.name == 'nt' else 'clear')
        print("=" * 56)
        print("   KICK VIEWER BOT - TESTTOR (20 Instances)   ")
        print("=" * 56 + "\n")
        file_proxies = load_proxies_from_file(PROXIES_FILE)
        if file_proxies:
            proxy_mode = "external"
            all_proxies.extend(file_proxies)
            calculate_token_settings(max(len(all_proxies) // 15, 1))
        else:
            proxy_mode = "tor"
            reset_data_dirs(TOR_INSTANCES)
            print(f"[*] Launching {len(TOR_INSTANCES)} Tor instances...")
            start_tor_instances(TOR_INSTANCES)
            wait_for_bootstrap(TOR_INSTANCES, timeout=240)
            for inst in TOR_INSTANCES:
                for port in inst["socks"]:
                    all_proxies.append(f"socks5://127.0.0.1:{port}")
            calculate_token_settings(len(TOR_INSTANCES))
        channel_input = input("Target Channel Name or Link: ").strip()
        if channel_input: run(channel_input)
    except KeyboardInterrupt:
        stop = True
        cleanup_tor()
    except Exception as e:
        stop = True
        cleanup_tor()
