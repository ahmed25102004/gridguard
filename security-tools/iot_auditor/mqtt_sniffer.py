#!/usr/bin/env python3
"""GridGuard - Sprint 5 / Lane 7 / Scenario 3: MQTT packet sniffer (mqtt_sniffer).

Runs inside the 'sniffer' container, which shares the EMQX network namespace, so it sees
exactly what crosses the wire between the attack/sensor containers and the broker.

Commands
  capture   record traffic on ports 1883/8883 with tshark (stops on --seconds or a 'stop' line on stdin)
  analyze   prove that no MQTT payload is readable on the wire and that TLS 1.3 is in use
  selftest  NEGATIVE CONTROL: prove this sniffer really can see plaintext when plaintext exists
            (otherwise "zero leaks" could simply mean the sniffer is blind)

Exit code: 0 all checks passed, 1 a check failed, 2 tooling error.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

TSHARK = os.getenv("TSHARK", "tshark")
PLAIN_PORT = 1883
TLS_PORT = 8883

# Strings that would appear in the clear if an MQTT session were not encrypted:
# topic names, telemetry JSON keys, asset ids / usernames used by the audit.
DEFAULT_NEEDLES = [
    "grid/substations",
    "sub-cairo-north",
    "feeder-01",
    "/telemetry",
    "temperature",
    "load_percentage",
    "sf6_pressure",
    '"marker"',
    "asset_id",
    "11111111-1111-4111",
    "22222222-2222-4222",
    "gridguard-ingest",
]

FIELDS = [
    "frame.time_epoch", "ip.src", "ip.dst", "tcp.stream", "tcp.srcport", "tcp.dstport",
    "tcp.flags", "tcp.len", "tcp.payload",
    "tls.handshake.type", "tls.record.content_type", "tls.handshake.extensions.supported_version",
    # TLS 1.3 hides the real record type; the outer (opaque) type 23 is what tshark can see.
    "tls.record.opaque_type",
]


# --------------------------------------------------------------------------- capture
class Capture:
    """tshark capture with a reliable 'ready' signal."""

    def __init__(self, iface: str, bpf: str, out: Path):
        self.iface, self.bpf, self.out = iface, bpf, Path(out)
        self.proc: Optional[subprocess.Popen] = None
        self.stderr_lines: list[str] = []
        self._ready = threading.Event()

    def start(self, timeout: float = 20.0) -> None:
        self.out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [TSHARK, "-i", self.iface, "-f", self.bpf, "-n", "-q", "-w", str(self.out)]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

        def pump() -> None:
            assert self.proc and self.proc.stderr
            for line in self.proc.stderr:
                self.stderr_lines.append(line.rstrip())
                if "Capturing on" in line:
                    self._ready.set()

        threading.Thread(target=pump, daemon=True).start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._ready.is_set():
                time.sleep(0.5)  # let dumpcap finish opening the socket
                return
            if self.proc.poll() is not None:
                break
            time.sleep(0.05)
        raise RuntimeError("tshark did not start capturing: " + " | ".join(self.stderr_lines[-5:]))

    def stop(self) -> int:
        """Stop the capture and return the pcap size in bytes."""
        if self.proc and self.proc.poll() is None:
            time.sleep(0.5)  # let in-flight packets reach the capture file
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        return self.out.stat().st_size if self.out.exists() else 0


# --------------------------------------------------------------------------- analysis
def _flags(value: str) -> int:
    value = (value or "").strip()
    if not value:
        return 0
    return int(value, 16) if value.lower().startswith("0x") else int(value)


def _int(value: str) -> int:
    value = (value or "").strip()
    return int(value) if value.isdigit() else 0


def read_packets(pcap: Path, tls_ports: list[int]) -> list[dict[str, str]]:
    """One dict per packet. Falls back to fewer fields if this tshark build lacks one of them."""
    fields = list(FIELDS)
    while True:
        cmd = [TSHARK, "-r", str(pcap), "-n", "-T", "fields",
               "-E", "separator=/t", "-E", "occurrence=a", "-E", "aggregator=,"]
        for port in tls_ports:
            cmd += ["-d", f"tcp.port=={port},tls"]
        for field in fields:
            cmd += ["-e", field]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if done.returncode == 0:
            break
        if "tls.record.opaque_type" in done.stderr and "tls.record.opaque_type" in fields:
            fields.remove("tls.record.opaque_type")
            continue
        raise RuntimeError(f"tshark failed: {done.stderr[-400:]}")
    rows = []
    for line in done.stdout.splitlines():
        cols = line.split("\t")
        cols += [""] * (len(fields) - len(cols))
        rows.append(dict(zip(fields, cols)))
    return rows


def analyze(pcap: Path, ports: dict[int, str], needles: list[str]) -> dict:
    """ports maps a TCP port to 'plain' or 'tls'."""
    rows = read_packets(pcap, [p for p, kind in ports.items() if kind == "tls"])
    per_port = {p: {"kind": k, "packets": 0, "payload_bytes": 0, "syn_attempts": 0, "rst_replies": 0,
                    "client_hellos": 0, "server_hello_tls13": 0, "server_hello_other": 0,
                    "encrypted_records": 0, "cleartext_alerts": 0} for p, k in ports.items()}
    buffers: dict[tuple, bytearray] = defaultdict(bytearray)
    attempts: list[dict] = []
    attempt_counter: Counter = Counter()

    for row in rows:
        ts, src, stream = row["frame.time_epoch"], row["ip.src"], row["tcp.stream"]
        sport_s, dport_s = row["tcp.srcport"], row["tcp.dstport"]
        flags_s, tlen_s, payload_hex = row["tcp.flags"], row["tcp.len"], row["tcp.payload"]
        hs, sver = row["tls.handshake.type"], row["tls.handshake.extensions.supported_version"]
        ctype = ",".join(x for x in (row["tls.record.content_type"], row.get("tls.record.opaque_type", "")) if x)
        sport, dport = _int(sport_s), _int(dport_s)
        port = dport if dport in ports else sport if sport in ports else None
        if port is None:
            continue
        st = per_port[port]
        st["packets"] += 1
        st["payload_bytes"] += _int(tlen_s)
        flags = _flags(flags_s)
        if flags & 0x02 and not flags & 0x10 and dport == port:
            st["syn_attempts"] += 1
            attempt_counter[(src, port)] += 1
            if len(attempts) < 100:
                when = datetime.datetime.fromtimestamp(float(ts), datetime.timezone.utc).isoformat(timespec="milliseconds")
                attempts.append({"time_utc": when, "src_ip": src, "dst_port": port})
        if flags & 0x04 and sport == port:
            st["rst_replies"] += 1
        raw_hex = (payload_hex or "").replace(":", "").replace(" ", "")
        if raw_hex:
            try:
                buffers[(stream, src, sport)] += bytes.fromhex(raw_hex)
            except ValueError:
                pass
        hs_types = [h for h in hs.split(",") if h]
        record_types = [c for c in ctype.split(",") if c]
        if "1" in hs_types:
            st["client_hellos"] += 1
        if "2" in hs_types:
            if "0x0304" in sver.lower():
                st["server_hello_tls13"] += 1
            else:
                st["server_hello_other"] += 1
        if "23" in record_types:
            st["encrypted_records"] += 1
        if "21" in record_types:
            st["cleartext_alerts"] += 1

    hits = {needle: 0 for needle in needles}
    for buf in buffers.values():
        data = bytes(buf)
        for needle in needles:
            hits[needle] += data.count(needle.encode())
    found = {n: c for n, c in hits.items() if c}

    return {
        "pcap": str(pcap),
        "packets_in_scope": sum(p["packets"] for p in per_port.values()),
        "ports": per_port,
        "plaintext_needles_checked": len(needles),
        "plaintext_needles_found": found,
        "connection_attempts_by_source": [
            {"src_ip": ip, "dst_port": port, "syn_count": n} for (ip, port), n in sorted(attempt_counter.items())],
        "connection_attempts_first_100": attempts,
    }


def audit_verdict(result: dict) -> dict:
    plain = result["ports"].get(PLAIN_PORT, {"payload_bytes": 0})
    tls = result["ports"].get(TLS_PORT, {"packets": 0, "server_hello_tls13": 0, "server_hello_other": 0,
                                         "encrypted_records": 0})
    checks = {
        "capture_has_tls_traffic": tls["packets"] > 0,
        "no_payload_bytes_on_1883": plain["payload_bytes"] == 0,
        "no_plaintext_mqtt_content_on_wire": not result["plaintext_needles_found"],
        "tls13_negotiated": tls["server_hello_tls13"] > 0,
        "only_tls13_negotiated": tls["server_hello_other"] == 0,
        "encrypted_records_observed": tls["encrypted_records"] > 0,
    }
    return {"checks": checks, "passed": all(checks.values())}


# --------------------------------------------------------------------------- self-test (negative control)
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | 0x80 if n else byte)
        if not n:
            return bytes(out)


def _utf8(text: str) -> bytes:
    raw = text.encode()
    return len(raw).to_bytes(2, "big") + raw


def mqtt_connect(client_id: str, user: str, password: str) -> bytes:
    body = _utf8("MQTT") + bytes([4, 0xC2]) + (60).to_bytes(2, "big") + _utf8(client_id) + _utf8(user) + _utf8(password)
    return b"\x10" + _varint(len(body)) + body


def mqtt_publish(topic: str, payload: str) -> bytes:
    body = _utf8(topic) + payload.encode()
    return b"\x30" + _varint(len(body)) + body


def selftest(out_dir: Path) -> dict:
    """Send REAL plaintext MQTT to a throw-away listener and make sure the pipeline sees it."""
    port = 1884  # never touch 1883: that port must stay closed on the broker
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(1)

    def serve() -> None:
        conn, _ = server.accept()
        with conn:
            conn.settimeout(3)
            try:
                conn.recv(4096)
                conn.sendall(b"\x20\x02\x00\x00")  # CONNACK accepted
                while conn.recv(4096):
                    pass
            except (socket.timeout, OSError):
                pass

    threading.Thread(target=serve, daemon=True).start()
    pcap = Path(out_dir) / "selftest_plaintext.pcapng"
    capture = Capture("lo", f"tcp port {port}", pcap)
    capture.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
            client.sendall(mqtt_connect("selftest-client", "11111111-1111-4111-8111-111111111111", "selftest-not-a-secret"))
            client.recv(16)
            topic = "grid/substations/sub-cairo-north/feeders/feeder-01/assets/selftest/telemetry"
            client.sendall(mqtt_publish(topic, json.dumps({"temperature": 99.9, "marker": "selftest"})))
            time.sleep(0.5)
    finally:
        size = capture.stop()
        server.close()
    result = analyze(pcap, {port: "plain"}, DEFAULT_NEEDLES)
    sees_plaintext = bool(result["plaintext_needles_found"]) and result["ports"][port]["payload_bytes"] > 0
    return {"pcap_bytes": size, "analysis": result, "sniffer_detects_plaintext": sees_plaintext}


# --------------------------------------------------------------------------- CLI
def cmd_capture(args: argparse.Namespace) -> int:
    capture = Capture(args.iface, args.filter, Path(args.out))
    try:
        capture.start()
    except RuntimeError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2
    print("READY", flush=True)
    stop = threading.Event()

    def watch_stdin() -> None:
        for line in sys.stdin:  # EOF is ignored on purpose (docker exec without -i closes stdin)
            if line.strip().lower() == "stop":
                stop.set()
                return

    threading.Thread(target=watch_stdin, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        stop.wait(args.seconds)
    except KeyboardInterrupt:
        pass
    size = capture.stop()
    print(f"CAPTURE_DONE bytes={size} file={args.out}", flush=True)
    return 0 if size > 0 else 2


def cmd_analyze(args: argparse.Namespace) -> int:
    pcap = Path(args.pcap)
    if not pcap.is_file():
        print(f"ERROR pcap not found: {pcap}", file=sys.stderr)
        return 2
    needles = DEFAULT_NEEDLES + list(args.needle or [])
    try:
        result = analyze(pcap, {PLAIN_PORT: "plain", TLS_PORT: "tls"}, needles)
    except RuntimeError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2
    verdict = audit_verdict(result)
    report = {"analysis": result, "verdict": verdict}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for port, st in result["ports"].items():
            print(f"port {port} ({st['kind']}): packets={st['packets']} payload_bytes={st['payload_bytes']} "
                  f"syn={st['syn_attempts']} rst={st['rst_replies']} client_hello={st['client_hellos']} "
                  f"tls13={st['server_hello_tls13']} other={st['server_hello_other']} encrypted={st['encrypted_records']}")
        print(f"plaintext needles checked={result['plaintext_needles_checked']} found={result['plaintext_needles_found'] or 'NONE'}")
        for src in result["connection_attempts_by_source"]:
            print(f"connection attempts: {src['src_ip']} -> :{src['dst_port']} x{src['syn_count']}")
        for name, ok in verdict["checks"].items():
            print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    return 0 if verdict["passed"] else 1


def cmd_selftest(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        try:
            outcome = selftest(Path(args.out_dir or tmp))
        except (RuntimeError, OSError) as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(outcome, indent=2))
    else:
        found = outcome["analysis"]["plaintext_needles_found"]
        print(f"pcap bytes={outcome['pcap_bytes']}  plaintext needles seen={sorted(found)}")
        print(f"[{'PASS' if outcome['sniffer_detects_plaintext'] else 'FAIL'}] sniffer_detects_plaintext "
              "(negative control: the sniffer CAN see a leak when one exists)")
    return 0 if outcome["sniffer_detects_plaintext"] else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="GridGuard Scenario 3 MQTT packet sniffer")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="record traffic with tshark")
    cap.add_argument("--iface", default=os.getenv("SNIFF_IFACE", "eth0"))
    cap.add_argument("--filter", default=f"tcp port {PLAIN_PORT} or tcp port {TLS_PORT}")
    cap.add_argument("--out", default="/tmp/audit.pcapng")
    cap.add_argument("--seconds", type=float, default=60.0)
    cap.set_defaults(func=cmd_capture)

    ana = sub.add_parser("analyze", help="analyze a capture")
    ana.add_argument("--pcap", default="/tmp/audit.pcapng")
    ana.add_argument("--needle", action="append", help="extra plaintext string that must NOT appear")
    ana.add_argument("--json", action="store_true")
    ana.set_defaults(func=cmd_analyze)

    st = sub.add_parser("selftest", help="negative control: sniffer must detect real plaintext")
    st.add_argument("--out-dir", default=None)
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_selftest)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())