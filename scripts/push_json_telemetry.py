"""
GridGuard Local Hardware JSON Telemetry Bridge
----------------------------------------------
Pushes hardware sensor readings from a local .json / .ndjson file (once or in --watch mode)
directly into the GridGuard backend POST /telemetry/ingest endpoint so the live Web Dashboard
updates in real time.

Usage examples:
    python scripts/push_json_telemetry.py readings.json
    python scripts/push_json_telemetry.py readings.json --watch
    python scripts/push_json_telemetry.py readings.json --url http://localhost:8000/telemetry/ingest
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def parse_json_payload(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        return []
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        rows = []
        for line in stripped.splitlines():
            clean = line.strip()
            if clean:
                rows.append(json.loads(clean))
        return rows


def post_payload(url: str, device_key: str, payload: Any) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url=url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Device-Key": device_key,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def push_file(file_path: Path, url: str, device_key: str) -> None:
    text = file_path.read_text(encoding="utf-8-sig")
    payload = parse_json_payload(text)
    if isinstance(payload, list) and not payload:
        print("[=] File is empty; waiting for JSON telemetry readings...")
        return
    result = post_payload(url, device_key, payload)
    print(
        f"[+] Ingested {result.get('ingested_count', 0)} reading(s) "
        f"| Alerts triggered: {result.get('alerts_triggered', 0)}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Push hardware JSON telemetry to GridGuard")
    parser.add_argument("json_file", type=Path, help="Path to hardware .json / .ndjson file")
    parser.add_argument(
        "--url",
        default=os.getenv("GRIDGUARD_INGEST_URL", "http://localhost:8000/telemetry/ingest"),
        help="Backend ingest URL",
    )
    parser.add_argument(
        "--device-key",
        default=os.getenv("GRIDGUARD_DEVICE_KEY", "gridguard-esp32-dev-key-2026"),
        help="X-Device-Key header value",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Watch the JSON file and automatically push whenever it updates",
    )
    parser.add_argument("--interval", type=float, default=1.0, help="Watch poll interval in seconds")
    args = parser.parse_args()

    if not args.watch:
        if not args.json_file.exists():
            print(f"[!] File not found: {args.json_file}", file=sys.stderr)
            return 1
        try:
            push_file(args.json_file, args.url, args.device_key)
            return 0
        except urllib.error.HTTPError as exc:
            print(f"[!] HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"[!] Failed: {exc}", file=sys.stderr)
            return 1

    print(f"[*] Watching {args.json_file} -> {args.url} (Ctrl+C to stop)")
    last_sig: tuple[int, int] | None = None
    while True:
        try:
            if args.json_file.exists():
                stat = args.json_file.stat()
                sig = (stat.st_mtime_ns, stat.st_size)
                if sig != last_sig and stat.st_size > 0:
                    push_file(args.json_file, args.url, args.device_key)
                    last_sig = sig
            time.sleep(args.interval)
        except KeyboardInterrupt:
            print("\n[*] Watcher stopped.")
            return 0
        except Exception as exc:
            print(f"[!] Error during watch cycle: {exc}", file=sys.stderr)
            time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
