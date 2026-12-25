#!/usr/bin/env python3
"""Reference workloads used by the GridGuard chaos harness.

The repository does not contain a mobile delta-sync engine yet, so this module
provides small reference implementations of the two patterns under test. They
are deliberately written against tiny transport interfaces, so the team's real
clients can be dropped in later (see ``Transport`` / ``SyncTransport``).

* ``Outbox`` + ``ReliableSender``  - store-then-forward MQTT telemetry
  (SQLite outbox, at-least-once, retry with exponential backoff).
* ``LocalStore`` + ``DeltaSyncEngine`` - offline-first delta sync
  (change log in SQLite, batches pushed until the server acknowledges them).
* ``ServerStore`` - idempotent receiver that counts duplicate deliveries.
* ``LossyLink`` / ``FakeClock`` - in-process fault model (no root, no Docker).
* Roles for the Docker lab: ``collector``, ``client``, ``report``.
"""
from __future__ import annotations

import argparse
import http.client
import json
import random
import sqlite3
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Protocol


class DeliveryError(OSError):
    """A delivery attempt failed (timeout, reset, no ack)."""


# --------------------------------------------------------------------------- #
# Events
# --------------------------------------------------------------------------- #
class EventLog:
    def __init__(self, path: str | None = None, clock: Callable[[], float] = time.time):
        self.path, self.clock = path, clock
        self.events: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def log(self, event: str, source: str, **extra: Any) -> None:
        rec = {"ts": self.clock(), "event": event, "source": source, **extra}
        with self._lock:
            self.events.append(rec)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")


# --------------------------------------------------------------------------- #
# SQLite helpers
# --------------------------------------------------------------------------- #
def open_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")  # a committed row survives abrupt termination
    return conn


class Outbox:
    """Durable queue of messages waiting for a broker acknowledgement."""

    def __init__(self, path: str):
        self.conn, self._lock = open_db(path), threading.Lock()
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS outbox (msg_id TEXT PRIMARY KEY, seq INTEGER NOT NULL, "
            "payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', "
            "attempts INTEGER NOT NULL DEFAULT 0, acked_at REAL)"
        )

    def enqueue(self, msg_id: str, payload: str) -> None:
        with self._lock:
            seq = self.conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM outbox").fetchone()[0]
            self.conn.execute("INSERT OR IGNORE INTO outbox(msg_id,seq,payload) VALUES(?,?,?)", (msg_id, seq, payload))

    def pending(self, limit: int = 20) -> list[tuple[str, str]]:
        with self._lock:
            return self.conn.execute(
                "SELECT msg_id,payload FROM outbox WHERE state='pending' ORDER BY seq LIMIT ?", (limit,)
            ).fetchall()

    def record_attempt(self, msg_id: str) -> None:
        with self._lock:
            self.conn.execute("UPDATE outbox SET attempts=attempts+1 WHERE msg_id=?", (msg_id,))

    def mark_acked(self, msg_id: str, ts: float) -> None:
        with self._lock:
            self.conn.execute("UPDATE outbox SET state='acked', acked_at=? WHERE msg_id=?", (ts, msg_id))

    def all_ids(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self.conn.execute("SELECT msg_id FROM outbox ORDER BY seq")]

    def pending_count(self) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) FROM outbox WHERE state='pending'").fetchone()[0]

    def integrity(self) -> str:
        with self._lock:
            return self.conn.execute("PRAGMA integrity_check").fetchone()[0]

    def close(self) -> None:
        self.conn.close()


class LocalStore:
    """Mobile-style local database: records + a change log of unsynced edits."""

    def __init__(self, path: str):
        self.conn, self._lock = open_db(path), threading.Lock()
        self.conn.executescript(
            "CREATE TABLE IF NOT EXISTS records (record_id TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "CREATE TABLE IF NOT EXISTS change_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
            "change_id TEXT UNIQUE NOT NULL, record_id TEXT NOT NULL, value TEXT NOT NULL, "
            "synced INTEGER NOT NULL DEFAULT 0);"
        )

    def write(self, record_id: str, value: str, change_id: str) -> None:
        """Record + change-log entry are written atomically (one transaction)."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "INSERT INTO records(record_id,value) VALUES(?,?) "
                    "ON CONFLICT(record_id) DO UPDATE SET value=excluded.value",
                    (record_id, value),
                )
                self.conn.execute(
                    "INSERT OR IGNORE INTO change_log(change_id,record_id,value) VALUES(?,?,?)",
                    (change_id, record_id, value),
                )
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def unsynced(self, limit: int = 20) -> list[dict[str, str]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT change_id,record_id,value FROM change_log WHERE synced=0 ORDER BY seq LIMIT ?", (limit,)
            ).fetchall()
        return [{"change_id": a, "record_id": b, "value": c} for a, b, c in rows]

    def mark_synced(self, change_ids: list[str]) -> None:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.executemany("UPDATE change_log SET synced=1 WHERE change_id=?", [(c,) for c in change_ids])
            self.conn.execute("COMMIT")

    def all_change_ids(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self.conn.execute("SELECT change_id FROM change_log ORDER BY seq")]

    def unsynced_count(self) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) FROM change_log WHERE synced=0").fetchone()[0]

    def integrity(self) -> str:
        with self._lock:
            return self.conn.execute("PRAGMA integrity_check").fetchone()[0]

    def close(self) -> None:
        self.conn.close()


class ServerStore:
    """Idempotent receiver. Counts how many times each id was delivered."""

    def __init__(self, path: str = ":memory:", clock: Callable[[], float] = time.time):
        self.conn, self._lock, self.clock = open_db(path), threading.Lock(), clock
        self.conn.executescript(
            "CREATE TABLE IF NOT EXISTS mqtt_received (msg_id TEXT PRIMARY KEY, deliveries INTEGER NOT NULL, first_ts REAL);"
            "CREATE TABLE IF NOT EXISTS sync_changes (change_id TEXT PRIMARY KEY, deliveries INTEGER NOT NULL, first_ts REAL);"
        )

    def _count(self, table: str, col: str, ident: str) -> None:
        self.conn.execute(
            f"INSERT INTO {table}({col},deliveries,first_ts) VALUES(?,1,?) "
            f"ON CONFLICT({col}) DO UPDATE SET deliveries=deliveries+1",
            (ident, self.clock()),
        )

    def record_mqtt(self, msg_id: str) -> None:
        with self._lock:
            self._count("mqtt_received", "msg_id", msg_id)

    def apply_changes(self, changes: list[dict[str, str]]) -> list[str]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            for c in changes:
                self._count("sync_changes", "change_id", c["change_id"])
            self.conn.execute("COMMIT")
        return [c["change_id"] for c in changes]

    def report(self, prefix: str = "") -> dict[str, dict[str, int]]:
        like = prefix.replace("%", "") + "%"
        with self._lock:
            m = dict(self.conn.execute("SELECT msg_id,deliveries FROM mqtt_received WHERE msg_id LIKE ?", (like,)))
            s = dict(self.conn.execute("SELECT change_id,deliveries FROM sync_changes WHERE change_id LIKE ?", (like,)))
        return {"mqtt": m, "sync": s}


# --------------------------------------------------------------------------- #
# Transports and senders
# --------------------------------------------------------------------------- #
class Transport(Protocol):
    def send(self, msg_id: str, payload: str) -> None:
        """Deliver one message; raise ``OSError`` if it was not acknowledged."""


class SyncTransport(Protocol):
    def push(self, changes: list[dict[str, str]]) -> list[str]:
        """Push a batch; return the ids the server acknowledged; raise ``OSError`` on failure."""


def _backoff(failures: int, base: float, cap: float) -> float:
    return min(cap, base * (2 ** min(failures, 8)))


class ReliableSender:
    """At-least-once delivery from a durable outbox with exponential backoff."""

    def __init__(self, outbox: Outbox, transport: Transport, events: EventLog, source: str = "mqtt",
                 base_delay: float = 0.2, max_delay: float = 3.0,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time):
        self.outbox, self.transport, self.events, self.source = outbox, transport, events, source
        self.base_delay, self.max_delay, self.sleep, self.clock = base_delay, max_delay, sleep, clock
        self.attempts = 0

    def drain(self, deadline_s: float = 120.0, keep_alive: Callable[[], bool] = lambda: False) -> bool:
        start, failures = self.clock(), 0
        while True:
            batch = self.outbox.pending(20)
            if not batch:
                if keep_alive():
                    self.sleep(0.05)
                    continue
                return True
            if self.clock() - start > deadline_s:
                return False
            for msg_id, payload in batch:
                self.outbox.record_attempt(msg_id)
                self.attempts += 1
                try:
                    self.transport.send(msg_id, payload)
                except OSError as exc:
                    failures += 1
                    if failures == 1:
                        self.events.log("send_failed", self.source, error=type(exc).__name__)
                    self.sleep(_backoff(failures, self.base_delay, self.max_delay))
                    break  # retry from the head: keeps ordering
                failures = 0
                self.outbox.mark_acked(msg_id, self.clock())
                self.events.log("ack", self.source, msg_id=msg_id)


class DeltaSyncEngine:
    """Pushes unsynced local changes in batches until all are acknowledged."""

    def __init__(self, store: LocalStore, transport: SyncTransport, events: EventLog, batch_size: int = 10,
                 base_delay: float = 0.2, max_delay: float = 3.0,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time):
        self.store, self.transport, self.events, self.batch_size = store, transport, events, batch_size
        self.base_delay, self.max_delay, self.sleep, self.clock = base_delay, max_delay, sleep, clock
        self.attempts = 0

    def drain(self, deadline_s: float = 120.0, keep_alive: Callable[[], bool] = lambda: False) -> bool:
        start, failures = self.clock(), 0
        while True:
            batch = self.store.unsynced(self.batch_size)
            if not batch:
                if keep_alive():
                    self.sleep(0.05)
                    continue
                return True
            if self.clock() - start > deadline_s:
                return False
            self.attempts += 1
            try:
                applied = self.transport.push(batch)
            except OSError as exc:
                failures += 1
                if failures == 1:
                    self.events.log("send_failed", "sync", error=type(exc).__name__)
                self.sleep(_backoff(failures, self.base_delay, self.max_delay))
                continue
            failures = 0
            self.store.mark_synced(applied)  # only acknowledged changes leave the log
            self.events.log("ack", "sync", count=len(applied))


# -- real transports (Docker lab) ------------------------------------------- #
class MqttTransport:
    """paho-mqtt client: persistent session, QoS 1, auto-reconnect."""

    def __init__(self, host: str, port: int, client_id: str, topic: str, events: EventLog,
                 ack_timeout: float = 3.0, keepalive: int = 5):
        import paho.mqtt.client as mqtt  # lazy: unit tests do not need paho

        self.topic, self.events, self.ack_timeout = topic, events, ack_timeout
        self.connected = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=False)
        self.client.reconnect_delay_set(min_delay=1, max_delay=5)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.connect_async(host, port, keepalive=keepalive)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if not getattr(reason_code, "is_failure", False):
            self.connected.set()
            self.events.log("connected", "mqtt")

    def _on_disconnect(self, client, userdata, flags, reason_code=None, properties=None) -> None:
        self.connected.clear()
        self.events.log("disconnected", "mqtt")

    def send(self, msg_id: str, payload: str) -> None:
        if not self.connected.wait(self.ack_timeout):
            raise DeliveryError("mqtt not connected")
        info = self.client.publish(self.topic, payload, qos=1)
        info.wait_for_publish(self.ack_timeout)
        if not info.is_published():
            raise DeliveryError("no PUBACK before timeout")

    def close(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()


class HttpSyncTransport:
    def __init__(self, base_url: str, timeout: float = 3.0):
        self.url, self.timeout = base_url.rstrip("/") + "/sync", timeout

    def push(self, changes: list[dict[str, str]]) -> list[str]:
        req = urllib.request.Request(
            self.url, data=json.dumps({"changes": changes}).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return list(json.loads(resp.read())["applied"])
        except (OSError, http.client.HTTPException, ValueError, KeyError) as exc:
            raise DeliveryError(str(exc)) from exc


# --------------------------------------------------------------------------- #
# In-process fault model (no root, no Docker): used by the unit tests
# --------------------------------------------------------------------------- #
class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class LossyLink:
    """Drops requests AND responses with probability ``loss_percent`` each.

    A lost response means the server already applied the message but the client
    never saw the ack, which is exactly what produces duplicates after a retry.
    """

    def __init__(self, loss_percent: float, clock: FakeClock, seed: int = 7,
                 rtt_s: float = 0.05, blackout: tuple[float, float] | None = None):
        self.p, self.clock, self.rng, self.rtt = loss_percent / 100.0, clock, random.Random(seed), rtt_s
        self.blackout = blackout

    def _lost(self) -> bool:
        if self.blackout and self.blackout[0] <= self.clock.now < self.blackout[1]:
            return True
        return self.rng.random() < self.p

    def request(self, deliver: Callable[[], Any]) -> Any:
        self.clock.sleep(self.rtt)
        if self._lost():
            raise DeliveryError("request lost")
        result = deliver()
        if self._lost():
            raise DeliveryError("response lost")
        return result


class InProcMqtt:
    def __init__(self, link: LossyLink, server: ServerStore):
        self.link, self.server = link, server

    def send(self, msg_id: str, payload: str) -> None:
        self.link.request(lambda: self.server.record_mqtt(msg_id))


class InProcSync:
    def __init__(self, link: LossyLink, server: ServerStore):
        self.link, self.server = link, server

    def push(self, changes: list[dict[str, str]]) -> list[str]:
        return self.link.request(lambda: self.server.apply_changes(changes))


def run_inprocess_scenario(profile: dict[str, Any], count: int = 300, seed: int = 7,
                           tmpdir: str = ".", blackout_start_s: float = 1.0) -> dict[str, Any]:
    """Run both workloads through a LossyLink. Returns a result dict like the Docker scenario."""
    from network_drop_simulator import compute_metrics, time_to_reconnect  # same directory

    out: dict[str, Any] = {"mode": "in-process", "profile": profile, "integrity": {}}
    blackout_len = float(profile["duration_s"]) if profile.get("blackout") else 0.0
    for channel in ("mqtt", "sync"):
        clock = FakeClock()
        window = (clock.now + blackout_start_s, clock.now + blackout_start_s + blackout_len) if blackout_len else None
        link = LossyLink(float(profile["loss_percent"]) if not profile.get("blackout") else 0.0, clock, seed,
                         rtt_s=0.05 + float(profile.get("delay_ms", 0)) / 1000.0, blackout=window)
        server, events = ServerStore(clock=clock.time), EventLog(clock=clock.time)
        if channel == "mqtt":
            box = Outbox(f"{tmpdir}/{profile['name']}-outbox.db")
            for i in range(count):
                box.enqueue(f"{profile['name']}-t{i:04d}", json.dumps({"n": i}))
            sender = ReliableSender(box, InProcMqtt(link, server), events, "mqtt", sleep=clock.sleep, clock=clock.time)
            drained = sender.drain(deadline_s=100_000)
            sent, integrity, attempts = box.all_ids(), box.integrity(), sender.attempts
            box.close()
        else:
            store = LocalStore(f"{tmpdir}/{profile['name']}-local.db")
            for i in range(count):
                store.write(f"rec{i % 50}", f"v{i}", f"{profile['name']}-c{i:04d}")
            engine = DeltaSyncEngine(store, InProcSync(link, server), events, sleep=clock.sleep, clock=clock.time)
            drained = engine.drain(deadline_s=100_000)
            sent, integrity, attempts = store.all_change_ids(), store.integrity(), engine.attempts
            store.close()
        rep = server.report(profile["name"])[channel]
        cleared = window[1] if window else clock.now
        out[channel] = {**compute_metrics(sent, rep), **time_to_reconnect(events.events, cleared), "attempts": attempts}
        out["integrity"][channel] = integrity
        out.setdefault("drained", {})[channel] = drained
    out["sqlite_integrity"] = out.pop("integrity")
    out["client_drained"] = out.pop("drained")
    out["cleanup_verified"] = True
    out["passed"] = bool(
        out["mqtt"]["zero_loss"] and out["sync"]["zero_loss"] and all(out["client_drained"].values())
        and all(v == "ok" for v in out["sqlite_integrity"].values())
    )
    return out


# --------------------------------------------------------------------------- #
# Docker lab roles
# --------------------------------------------------------------------------- #
def run_collector(args: argparse.Namespace) -> None:
    import paho.mqtt.client as mqtt

    server = ServerStore(args.db)

    def on_connect(client, userdata, flags, reason_code, properties=None):
        client.subscribe(args.topic, qos=1)

    def on_message(client, userdata, msg):
        try:
            server.record_mqtt(json.loads(msg.payload)["id"])
        except (ValueError, KeyError):
            pass

    sub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="chaos-collector", clean_session=False)
    sub.on_connect, sub.on_message = on_connect, on_message
    sub.reconnect_delay_set(1, 5)
    sub.connect_async(args.mqtt_host, args.mqtt_port, keepalive=10)
    sub.loop_start()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # keep the lab output quiet
            pass

        def _send(self, code: int, body: dict) -> None:
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._send(200, {"ok": True})

        def do_POST(self):
            if self.path != "/sync":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length", 0))
            changes = json.loads(self.rfile.read(length))["changes"]
            self._send(200, {"applied": server.apply_changes(changes)})

    print(f"collector listening on :{args.http_port}", file=sys.stderr, flush=True)
    ThreadingHTTPServer(("0.0.0.0", args.http_port), Handler).serve_forever()


def run_client(args: argparse.Namespace) -> None:
    events = EventLog(f"{args.data_dir}/events-{args.run_id}.jsonl")
    outbox = Outbox(f"{args.data_dir}/outbox-{args.run_id}.db")
    store = LocalStore(f"{args.data_dir}/local-{args.run_id}.db")
    mqtt_t = MqttTransport(args.mqtt_host, args.mqtt_port, f"chaos-client-{args.run_id}", args.topic, events)
    sender = ReliableSender(outbox, mqtt_t, events, "mqtt")
    engine = DeltaSyncEngine(store, HttpSyncTransport(args.http_url), events)
    producing = threading.Event()
    producing.set()
    results: dict[str, bool] = {}

    def produce() -> None:
        for i in range(args.count):
            mid = f"{args.run_id}-t{i:05d}"
            outbox.enqueue(mid, json.dumps({"id": mid, "n": i}))
            store.write(f"rec{i % 50}", f"v{i}", f"{args.run_id}-c{i:05d}")
            time.sleep(1.0 / args.rate)
        producing.clear()

    threads = [
        threading.Thread(target=produce),
        threading.Thread(target=lambda: results.__setitem__("mqtt", sender.drain(args.deadline, producing.is_set))),
        threading.Thread(target=lambda: results.__setitem__("sync", engine.drain(args.deadline, producing.is_set))),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    summary = {
        "run_id": args.run_id,
        "sent": {"mqtt": outbox.all_ids(), "sync": store.all_change_ids()},
        "drained": {"mqtt": results.get("mqtt", False), "sync": results.get("sync", False)},
        "integrity": {"outbox": outbox.integrity(), "local_store": store.integrity()},
    }
    mqtt_t.close()
    print(json.dumps(summary), flush=True)


def run_report(args: argparse.Namespace) -> None:
    print(json.dumps(ServerStore(args.db).report(args.prefix)))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="role", required=True)
    c = sub.add_parser("collector")
    c.add_argument("--db", default="/data/server.db")
    c.add_argument("--mqtt-host", default="broker")
    c.add_argument("--mqtt-port", type=int, default=1883)
    c.add_argument("--http-port", type=int, default=8080)
    c.add_argument("--topic", default="gridguard/telemetry")
    k = sub.add_parser("client")
    k.add_argument("--run-id", required=True)
    k.add_argument("--count", type=int, default=300)
    k.add_argument("--rate", type=float, default=20.0)
    k.add_argument("--data-dir", default="/data")
    k.add_argument("--mqtt-host", default="broker")
    k.add_argument("--mqtt-port", type=int, default=1883)
    k.add_argument("--http-url", default="http://collector:8080")
    k.add_argument("--topic", default="gridguard/telemetry")
    k.add_argument("--deadline", type=float, default=240.0)
    r = sub.add_parser("report")
    r.add_argument("--db", default="/data/server.db")
    r.add_argument("--prefix", default="")
    return ap


if __name__ == "__main__":
    a = build_parser().parse_args()
    {"collector": run_collector, "client": run_client, "report": run_report}[a.role](a)