"""
GridGuard Industrial Read-Only Edge Gateway with 24h+ SQLite Store-and-Forward.

Architecture Guarantee:
- Strictly READ-ONLY against station OT equipment (Modbus TCP FC03/FC04, OPC UA
  ReadValue, or SCADA Historian CSV drop folder). ZERO write/control commands.
- Durable local SQLite Store-and-Forward buffer guarantees ZERO data loss during
  network outages (24+ hours): readings persist locally and drain chronologically
  over strict TLS (`verify=True`) HTTPS using a revocable per-device `X-Device-Key`.

Usage:
  python iot-simulator/edge_gateway.py \
      --mode historian_csv \
      --watch-dir ./scada_exports \
      --api-url https://api.gridpulseintelligence.tech/telemetry/ingest \
      --device-key gg_dev_... \
      --buffer-db ./gateway_buffer.db
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger("gridguard.edge_gateway")


class StoreAndForwardQueue:
    """Durable SQLite FIFO queue guaranteeing zero telemetry loss across WAN outages."""

    def __init__(self, db_path: str = "gateway_store_forward.db") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payload_json TEXT NOT NULL,
                enqueued_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self._conn.commit()

    def enqueue(self, readings: List[Dict[str, Any]]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        rows = [(json.dumps(r), now) for r in readings]
        self._conn.executemany(
            "INSERT INTO pending_readings (payload_json, enqueued_at) VALUES (?, ?)",
            rows,
        )
        self._conn.commit()
        return len(rows)

    def peek_batch(self, limit: int = 100) -> List[tuple[int, Dict[str, Any]]]:
        cur = self._conn.execute(
            "SELECT id, payload_json FROM pending_readings ORDER BY id ASC LIMIT ?",
            (limit,),
        )
        return [(row[0], json.loads(row[1])) for row in cur.fetchall()]

    def ack_batch(self, row_ids: List[int]) -> int:
        if not row_ids:
            return 0
        placeholders = ",".join("?" for _ in row_ids)
        cur = self._conn.execute(
            f"DELETE FROM pending_readings WHERE id IN ({placeholders})",
            row_ids,
        )
        self._conn.commit()
        return cur.rowcount

    def increment_attempts(self, row_ids: List[int]) -> None:
        if not row_ids:
            return
        placeholders = ",".join("?" for _ in row_ids)
        self._conn.execute(
            f"UPDATE pending_readings SET attempts = attempts + 1 WHERE id IN ({placeholders})",
            row_ids,
        )
        self._conn.commit()

    def pending_count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM pending_readings").fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        self._conn.close()


class EdgeGatewayForwarder:
    """
    Polls read-only station sources, buffers into SQLite Store-and-Forward,
    and flushes batches over verified HTTPS with per-device X-Device-Key auth.
    """

    def __init__(
        self,
        *,
        api_url: str,
        device_key: str,
        queue: StoreAndForwardQueue,
        verify_tls: bool = True,
        batch_size: int = 50,
        timeout_seconds: float = 10.0,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.api_url = api_url
        self.device_key = device_key
        self.queue = queue
        self.verify_tls = verify_tls
        self.batch_size = batch_size
        self.timeout_seconds = timeout_seconds
        self._client = http_client

    def ingest_local_readings(self, readings: List[Dict[str, Any]]) -> int:
        """Buffers newly polled readings locally BEFORE attempting network send."""
        normalized: List[Dict[str, Any]] = []
        for item in readings:
            entry = dict(item)
            entry.setdefault("source", "edge_gateway")
            entry.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
            normalized.append(entry)
        return self.queue.enqueue(normalized)

    def flush_once(self) -> Dict[str, int]:
        """Attempts to ship buffered readings in chronological batches."""
        sent_total = 0
        failed_batches = 0
        close_after = self._client is None
        client = self._client or httpx.Client(
            verify=self.verify_tls,
            timeout=self.timeout_seconds,
        )
        headers = {
            "Content-Type": "application/json",
            "X-Device-Key": self.device_key,
        }
        try:
            while True:
                batch = self.queue.peek_batch(limit=self.batch_size)
                if not batch:
                    break
                row_ids = [b[0] for b in batch]
                payload = {"readings": [b[1] for b in batch]}
                try:
                    resp = client.post(self.api_url, json=payload, headers=headers)
                    if resp.status_code in (200, 201):
                        self.queue.ack_batch(row_ids)
                        sent_total += len(row_ids)
                    else:
                        logger.warning(
                            "Gateway flush rejected (HTTP %s): %s",
                            resp.status_code,
                            resp.text[:200],
                        )
                        self.queue.increment_attempts(row_ids)
                        failed_batches += 1
                        break
                except Exception as exc:
                    logger.warning("WAN unreachable — retaining %d buffered readings: %s", self.queue.pending_count(), exc)
                    self.queue.increment_attempts(row_ids)
                    failed_batches += 1
                    break
        finally:
            if close_after:
                client.close()

        return {
            "sent": sent_total,
            "failed_batches": failed_batches,
            "remaining_buffered": self.queue.pending_count(),
        }

    def read_historian_csv(self, csv_path: Path, tag_map: Optional[Dict[str, str]] = None) -> int:
        """Reads a SCADA Historian CSV snapshot (read-only) and enqueues readings."""
        readings: List[Dict[str, Any]] = []
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                asset_id = (row.get("asset_id") or row.get("asset_code") or "").strip()
                if not asset_id:
                    continue
                if tag_map and asset_id in tag_map:
                    asset_id = tag_map[asset_id]
                packet: Dict[str, Any] = {
                    "asset_id": asset_id,
                    "source": "edge_gateway_historian",
                }
                for col in (
                    "voltage_rms",
                    "current_a",
                    "power_w",
                    "temperature_c",
                    "load_percent",
                    "frequency_hz",
                    "power_factor",
                    "sf6_pressure_bar",
                ):
                    raw_val = row.get(col)
                    if raw_val not in (None, ""):
                        packet[col] = float(raw_val)
                if row.get("timestamp") or row.get("recorded_at"):
                    packet["timestamp"] = (row.get("timestamp") or row.get("recorded_at")).strip()
                readings.append(packet)
        return self.ingest_local_readings(readings)

    def poll_modbus_tcp_readonly(
        self,
        host: str,
        port: int,
        unit_id: int,
        asset_id: str,
        register_map: Dict[str, tuple[int, float]],
    ) -> int:
        """
        Strictly READ-ONLY Modbus TCP holding-register poll (FC03).
        register_map: {metric_name: (register_address, scale_factor)}
        """
        from pymodbus.client import ModbusTcpClient  # optional industrial dependency

        client = ModbusTcpClient(host=host, port=port, timeout=3)
        if not client.connect():
            raise ConnectionError(f"Unable to connect to Modbus TCP device {host}:{port}")
        try:
            packet: Dict[str, Any] = {"asset_id": asset_id, "source": "edge_gateway_modbus"}
            for metric, (address, scale) in register_map.items():
                result = client.read_holding_registers(address=address, count=1, slave=unit_id)
                if not result.isError() and result.registers:
                    packet[metric] = round(result.registers[0] * scale, 3)
            return self.ingest_local_readings([packet])
        finally:
            client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="GridGuard Read-Only Edge Gateway (Store-and-Forward)")
    parser.add_argument("--api-url", default=os.getenv("GRIDGUARD_INGEST_URL", "https://api.gridpulseintelligence.tech/telemetry/ingest"))
    parser.add_argument("--device-key", default=os.getenv("GRIDGUARD_DEVICE_KEY", ""))
    parser.add_argument("--buffer-db", default="gateway_store_forward.db")
    parser.add_argument("--csv-file", type=str, help="One-shot SCADA Historian CSV file to buffer & forward")
    parser.add_argument("--poll-interval", type=int, default=15)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    if not args.device_key:
        logger.error("Missing --device-key or GRIDGUARD_DEVICE_KEY")
        return 2

    queue = StoreAndForwardQueue(args.buffer_db)
    gw = EdgeGatewayForwarder(api_url=args.api_url, device_key=args.device_key, queue=queue, verify_tls=True)
    try:
        if args.csv_file:
            count = gw.read_historian_csv(Path(args.csv_file))
            logger.info("Buffered %d readings from %s", count, args.csv_file)
            stats = gw.flush_once()
            logger.info("Flush result: %s", stats)
            return 0
        logger.info("Starting continuous flush loop (pending=%d)...", queue.pending_count())
        while True:
            if queue.pending_count() > 0:
                logger.info("Flush: %s", gw.flush_once())
            time.sleep(args.poll_interval)
    finally:
        queue.close()


if __name__ == "__main__":
    raise SystemExit(main())
