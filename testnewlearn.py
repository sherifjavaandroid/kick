"""
testnewlearn.py — Educational async WebSocket connection-pooling demo.

Runs ENTIRELY against a local test server it starts itself. No proxies,
no external services, no credential minting against anything you don't own.

It demonstrates, with comments explaining the "why":

  1. ONE event loop, many tasks  (vs. thread-per-worker)
  2. asyncio.Queue producer/consumer with backpressure
  3. Concurrency limiting via asyncio.Semaphore (correct "batch sizing")
  4. Library-driven WebSocket keep-alive (heartbeat=)
  5. Health checks + exponential-backoff-with-jitter reconnection
  6. Graceful shutdown with task cancellation

Usage:
    python testnewlearn.py server          # just the test server
    python testnewlearn.py client           # just the client pool
    python testnewlearn.py both             # server + client in one process

    Optional: --connections N  --url ws://localhost:8080/ws
"""

import argparse
import asyncio
import contextlib
import random
import signal
import time

from aiohttp import (
    ClientSession,
    ClientTimeout,
    TCPConnector,
    WSMsgType,
    web,
)

HOST = "localhost"
PORT = 8080
WS_PATH = "/ws"


# --------------------------------------------------------------------------- #
#  LOCAL TEST SERVER
#  A trivial echo server so the whole demo is self-contained and offline.
# --------------------------------------------------------------------------- #
class _LiveCounter:
    """Closure-held state — avoids mutating the aiohttp app mapping
    after startup (which aiohttp deprecates)."""

    def __init__(self) -> None:
        self.live = 0


async def run_server() -> web.AppRunner:
    counter = _LiveCounter()

    async def ws_server_handler(request: web.Request) -> web.WebSocketResponse:
        # heartbeat=: the server itself sends pings and drops dead peers.
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        counter.live += 1
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await ws.send_str(f"echo:{msg.data}")
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        finally:
            counter.live -= 1
        return ws

    async def report() -> None:
        while True:
            await asyncio.sleep(2)
            print(f"[server] live connections: {counter.live}", flush=True)

    app = web.Application()
    app.router.add_get(WS_PATH, ws_server_handler)

    reporter: asyncio.Task = asyncio.create_task(report())

    async def _stop_reporter(_app: web.Application) -> None:
        reporter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reporter

    app.on_cleanup.append(_stop_reporter)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, HOST, PORT)
    await site.start()
    print(f"[server] listening on ws://{HOST}:{PORT}{WS_PATH}", flush=True)
    return runner


# --------------------------------------------------------------------------- #
#  SHARED STATE  (plain ints are fine: a single event loop = no data races)
# --------------------------------------------------------------------------- #
class Stats:
    def __init__(self) -> None:
        self.connected = 0
        self.reconnects = 0
        self.errors = 0
        self.messages = 0


# --------------------------------------------------------------------------- #
#  PRODUCER / CONSUMER
#  Lesson: the queue's maxsize IS the backpressure. Producers block on put()
#  when the pool is full, so you can never "over-produce", and consumers that
#  drain it simply create room — no starvation/oscillation, no tuning knobs.
# --------------------------------------------------------------------------- #
async def credential_producer(queue: "asyncio.Queue[str]", stop: asyncio.Event) -> None:
    n = 0
    while not stop.is_set():
        # Locally generated — purely to demonstrate the queue pattern.
        token = f"local-token-{n}"
        n += 1
        await queue.put(token)        # blocks here when queue is full == backpressure
        await asyncio.sleep(0)        # cooperative yield


# --------------------------------------------------------------------------- #
#  ONE CONNECTION  (supervised, self-healing)
#  Lesson: keep-alive is the library's job (heartbeat=). The supervisor adds
#  health-check + reconnect with exponential backoff AND jitter so that a
#  server blip doesn't cause a synchronized reconnect stampede.
# --------------------------------------------------------------------------- #
async def connection_supervisor(
    worker_id: int,
    session: ClientSession,
    url: str,
    queue: "asyncio.Queue[str]",
    sem: asyncio.Semaphore,
    stats: Stats,
    stop: asyncio.Event,
) -> None:
    backoff = 1.0
    while not stop.is_set():
        token = await queue.get()                 # consume one credential
        try:
            async with sem:                       # bound total in-flight connects
                async with session.ws_connect(
                    url,
                    heartbeat=20,                  # <-- correct keep-alive
                    timeout=ClientTimeout(total=15),
                ) as ws:
                    stats.connected += 1
                    backoff = 1.0                  # reset on a healthy connect
                    await ws.send_str(f"hello from {worker_id} ({token})")

                    last_seen = time.monotonic()
                    while not stop.is_set():
                        try:
                            msg = await asyncio.wait_for(ws.receive(), timeout=30)
                        except asyncio.TimeoutError:
                            # Health check: no traffic AND heartbeat would have
                            # already failed a truly dead socket, so just ping app-level.
                            await ws.send_str("keepalive")
                            continue
                        if msg.type == WSMsgType.TEXT:
                            stats.messages += 1
                            last_seen = time.monotonic()
                        elif msg.type in (WSMsgType.CLOSED, WSMsgType.ERROR):
                            break
                        if time.monotonic() - last_seen > 90:
                            break                  # health check tripped
        except Exception:
            stats.errors += 1
        finally:
            stats.connected = max(0, stats.connected - 1)

        if stop.is_set():
            break

        # Reconnect with exponential backoff + full jitter.
        stats.reconnects += 1
        sleep_for = random.uniform(0, backoff)
        backoff = min(backoff * 2, 30.0)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=sleep_for)


async def stats_reporter(stats: Stats, stop: asyncio.Event) -> None:
    while not stop.is_set():
        await asyncio.sleep(2)
        print(
            f"[client] connected={stats.connected} "
            f"reconnects={stats.reconnects} errors={stats.errors} "
            f"messages={stats.messages}",
            flush=True,
        )


# --------------------------------------------------------------------------- #
#  CLIENT POOL
#  Lesson: ONE session (so ONE connector / connection pool), ONE event loop,
#  N supervisor tasks. limit=0 lifts aiohttp's own cap so the *only* limiter
#  is your explicit Semaphore — which is the knob you actually reason about.
# --------------------------------------------------------------------------- #
async def run_client(url: str, connections: int) -> None:
    stop = asyncio.Event()
    stats = Stats()
    # maxsize gives backpressure; a few producers is plenty since it's local.
    queue: "asyncio.Queue[str]" = asyncio.Queue(maxsize=connections * 2)
    sem = asyncio.Semaphore(connections)  # cap simultaneous in-flight connects

    connector = TCPConnector(limit=0, limit_per_host=0, ttl_dns_cache=300)
    async with ClientSession(connector=connector) as session:
        tasks: list[asyncio.Task] = []
        for _ in range(4):
            tasks.append(asyncio.create_task(credential_producer(queue, stop)))
        tasks.append(asyncio.create_task(stats_reporter(stats, stop)))
        for wid in range(connections):
            tasks.append(
                asyncio.create_task(
                    connection_supervisor(
                        wid, session, url, queue, sem, stats, stop
                    )
                )
            )
            # Tiny stagger so the first burst doesn't thundering-herd the
            # local accept() queue. Not a rate-limit dodge — just smoothing.
            if wid % 100 == 0:
                await asyncio.sleep(0.01)

        loop = asyncio.get_running_loop()
        with contextlib.suppress(NotImplementedError):
            # POSIX clean shutdown; Windows falls back to KeyboardInterrupt.
            loop.add_signal_handler(signal.SIGINT, stop.set)
            loop.add_signal_handler(signal.SIGTERM, stop.set)

        try:
            await stop.wait()
        except KeyboardInterrupt:
            stop.set()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


# --------------------------------------------------------------------------- #
#  ENTRYPOINT
# --------------------------------------------------------------------------- #
async def main_async(mode: str, url: str, connections: int) -> None:
    runner = None
    try:
        if mode in ("server", "both"):
            runner = await run_server()
        if mode == "server":
            await asyncio.Event().wait()          # serve forever
        elif mode == "both":
            await asyncio.sleep(0.5)              # let the server bind first
            await run_client(url, connections)
        else:  # client
            await run_client(url, connections)
    finally:
        if runner is not None:
            await runner.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["server", "client", "both"])
    parser.add_argument("--url", default=f"ws://{HOST}:{PORT}{WS_PATH}")
    parser.add_argument("--connections", type=int, default=500)
    args = parser.parse_args()
    try:
        asyncio.run(main_async(args.mode, args.url, args.connections))
    except KeyboardInterrupt:
        print("\n[*] shutdown")


if __name__ == "__main__":
    main()
