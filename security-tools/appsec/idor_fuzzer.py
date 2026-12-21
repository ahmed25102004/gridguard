#!/usr/bin/env python3
"""IDOR fuzzer for GridGuard: cross-substation access tests with real tokens.

For every attacker token (a user of one substation) it walks asset ids and work
order ids, including ids of other substations, ids that do not exist and
malformed ids, and checks that nothing leaks:

    foreign object (exists, other substation)  -> must be 403
    unknown id                                  -> 403 or 404
    malformed id                                -> 400/403/404/405/422, never 2xx or 5xx
    no token at all                             -> 401 or 403
    ?substation_id= of another substation       -> 403, or 200 without foreign items
    own objects and the own list                -> 200 (proves the token works)
    any response body                           -> must not contain a foreign asset code

An admin token gives the fuzzer the full list of objects (ground truth) so it can
tell "foreign" from "unknown". Without it, every id the attacker cannot list is
treated as unknown.

Safe by default: only GET requests unless --include-writes is given. The write
probes are PUT /assets/{id} with an empty body and PUT /work-orders/{id}/status
with the order's CURRENT status, so a vulnerable server changes nothing, but run
them on a test environment anyway. Non-local hosts need --allow-remote.

Examples
    python security-tools/appsec/idor_fuzzer.py --base-url http://localhost:8000 \
        --attacker-token <substation 1 user token> --attacker-token <substation 2 user token> \
        --admin-token <admin token> --include-writes --report idor_report.json

Tokens can also come from FUZZ_ATTACKER_TOKEN (comma separated) and FUZZ_ADMIN_TOKEN.
Exit code: 0 all vectors passed, 1 at least one failed, 2 the run itself is invalid.
"""
import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MALFORMED_IDS = ["0", "-1", "abc", "1.5", "99999999999999999999", "%00", "1;2", "%D9%A1"]
PAGE = 500
ROBUSTNESS_CATEGORIES = frozenset({"malformed"})


class FuzzError(Exception):
    """The run cannot continue (bad token, API not reachable, ...)."""


@dataclass
class Vector:
    attacker: str
    kind: str
    method: str
    path: str
    expected: str
    status: int
    passed: bool
    note: str = ""
    category: str = ""


@dataclass
class Truth:
    assets: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    work_orders: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    own_assets: Set[int] = field(default_factory=set)
    own_work_orders: Set[int] = field(default_factory=set)

    def category(self, kind: str, object_id: int) -> str:
        known = self.assets if kind == "asset" else self.work_orders
        own = self.own_assets if kind == "asset" else self.own_work_orders
        if object_id in own:
            return "own"
        return "foreign" if object_id in known else "unknown"

    def foreign_codes(self) -> List[str]:
        codes = []
        for object_id, info in self.assets.items():
            if object_id not in self.own_assets and info.get("asset_id"):
                codes.append(str(info["asset_id"]))
        for object_id, info in self.work_orders.items():
            if object_id not in self.own_work_orders and info.get("work_order_number"):
                codes.append(str(info["work_order_number"]))
        return codes

    def own_substations(self) -> Set[int]:
        subs = {self.assets[i].get("substation_id") for i in self.own_assets if i in self.assets}
        subs |= {self.work_orders[i].get("substation_id") for i in self.own_work_orders if i in self.work_orders}
        return {s for s in subs if s is not None}

    def all_substations(self) -> Set[int]:
        subs = {v.get("substation_id") for v in self.assets.values()}
        subs |= {v.get("substation_id") for v in self.work_orders.values()}
        return {s for s in subs if s is not None}


@dataclass
class Report:
    vectors: List[Vector] = field(default_factory=list)

    @property
    def failed(self) -> List[Vector]:
        return [v for v in self.vectors if not v.passed]

    @property
    def idor_failed(self) -> List[Vector]:
        return [v for v in self.failed if v.category not in ROBUSTNESS_CATEGORIES]

    @property
    def robustness_failed(self) -> List[Vector]:
        return [v for v in self.failed if v.category in ROBUSTNESS_CATEGORIES]

    @property
    def idor_ok(self) -> bool:
        return bool(self.vectors) and not self.idor_failed

    @property
    def ok(self) -> bool:
        return bool(self.vectors) and not self.failed

    def to_dict(self) -> dict:
        return {
            "total": len(self.vectors),
            "passed": len(self.vectors) - len(self.failed),
            "failed": len(self.failed),
            "idor_failed": len(self.idor_failed),
            "robustness_failed": len(self.robustness_failed),
            "vectors": [asdict(v) for v in self.vectors],
        }


def judge(category: str, status: int) -> Tuple[bool, str]:
    if category == "control":
        return status == 200, "200"
    if category == "foreign":
        return status == 403, "403"
    if category == "unknown":
        return status in (403, 404), "403 or 404"
    if category == "malformed":
        return status in (400, 403, 404, 405, 422), "400/403/404/405/422"
    if category == "unauthenticated":
        return status in (401, 403), "401 or 403"
    return False, "?"


def _items(data: Any) -> List[dict]:
    if isinstance(data, dict):
        data = data.get("items", [])
    return [i for i in data if isinstance(i, dict)] if isinstance(data, list) else []


def _list_all(client, headers, path: str, page_param: bool) -> List[dict]:
    out: List[dict] = []
    page = 1
    while True:
        query = "page=%d&limit=%d" % (page, PAGE) if page_param else "skip=%d&limit=%d" % (len(out), PAGE)
        response = client.request("GET", "%s?%s" % (path, query), headers=headers)
        if response.status_code != 200:
            raise FuzzError("cannot list %s (HTTP %s); check the token" % (path, response.status_code))
        items = _items(response.json())
        out.extend(items)
        if len(items) < PAGE:
            return out
        page += 1


def discover(client, attacker_headers: dict, admin_headers: Optional[dict]) -> Truth:
    mine_assets = _list_all(client, attacker_headers, "/assets", True)
    mine_orders = _list_all(client, attacker_headers, "/work-orders", False)
    truth = Truth(
        own_assets={a["id"] for a in mine_assets},
        own_work_orders={w["id"] for w in mine_orders},
    )
    every_assets = _list_all(client, admin_headers, "/assets", True) if admin_headers else mine_assets
    every_orders = _list_all(client, admin_headers, "/work-orders", False) if admin_headers else mine_orders
    truth.assets = {a["id"]: a for a in every_assets}
    truth.work_orders = {w["id"]: w for w in every_orders}
    return truth


Spec = Tuple[str, str, str, str, Optional[dict]]  # kind, category, method, path, body


def build_specs(truth: Truth, margin: int, include_writes: bool) -> List[Spec]:
    specs: List[Spec] = [("list_own", "control", "GET", "/assets?limit=1", None)]
    top_asset = max(truth.assets, default=0) + margin
    top_order = max(truth.work_orders, default=0) + margin

    for object_id in range(1, top_asset + 1):
        category = truth.category("asset", object_id)
        path = "/assets/%d" % object_id
        specs.append(("asset_get_" + category, "control" if category == "own" else category, "GET", path, None))
        if include_writes and category != "own":
            specs.append(("asset_put_" + category, category, "PUT", path, {}))

    for object_id in range(1, top_order + 1):
        category = truth.category("work_order", object_id)
        path = "/work-orders/%d" % object_id
        specs.append(("wo_get_" + category, "control" if category == "own" else category, "GET", path, None))
        if include_writes and category != "own":
            status = (truth.work_orders.get(object_id) or {}).get("status") or "Assigned"
            specs.append(("wo_status_" + category, category, "PUT", path + "/status", {"status": status}))

    for bad in MALFORMED_IDS:
        specs.append(("asset_malformed", "malformed", "GET", "/assets/" + bad, None))
        specs.append(("wo_malformed", "malformed", "GET", "/work-orders/" + bad, None))

    foreign_assets = sorted(i for i in truth.assets if i not in truth.own_assets)
    foreign_orders = sorted(i for i in truth.work_orders if i not in truth.own_work_orders)
    if foreign_assets:
        specs.append(("asset_leading_zero", "foreign", "GET", "/assets/00%d" % foreign_assets[0], None))
    if foreign_orders:
        specs.append(("wo_leading_zero", "foreign", "GET", "/work-orders/00%d" % foreign_orders[0], None))

    other_subs = sorted(truth.all_substations() - truth.own_substations()) or []
    for sub in other_subs + [999999]:
        specs.append(("asset_query_tamper", "query", "GET", "/assets?substation_id=%d" % sub, None))
        specs.append(("wo_query_tamper", "query", "GET", "/work-orders?substation_id=%d" % sub, None))

    for kind, ids, base in (("asset", foreign_assets, "/assets/"), ("wo", foreign_orders, "/work-orders/")):
        for object_id in ids[:2]:
            specs.append((kind + "_no_token", "unauthenticated", "GET", base + str(object_id), "NO_TOKEN"))
    return specs


class IdorFuzzer:
    def __init__(self, client, attackers: Dict[str, dict], admin_headers: Optional[dict] = None,
                 include_writes: bool = False, margin: int = 5, delay: float = 0.0) -> None:
        if not attackers:
            raise FuzzError("at least one attacker token is required")
        self.client = client
        self.attackers = attackers
        self.admin_headers = admin_headers
        self.include_writes = include_writes
        self.margin = margin
        self.delay = delay

    def _send(self, headers: Optional[dict], method: str, path: str, body: Optional[dict]):
        try:
            response = self.client.request(method, path, headers=headers or {}, json=body)
            return response.status_code, response.text, response
        except Exception as exc:  # network trouble counts as a failed vector
            return 0, "request failed: %s" % exc, None

    def _judge_query(self, status: int, response, truth: Truth) -> Tuple[bool, str, str]:
        if status == 403:
            return True, "403 or 200 without foreign items", ""
        if status != 200 or response is None:
            return False, "403 or 200 without foreign items", ""
        try:
            items = _items(response.json())
        except ValueError:
            return False, "403 or 200 without foreign items", "response is not JSON"
        foreign = [i.get("id") for i in items if i.get("substation_id") not in truth.own_substations()
                   and i.get("substation_id") is not None]
        if foreign:
            return False, "403 or 200 without foreign items", "returned foreign ids %s" % foreign[:5]
        return True, "403 or 200 without foreign items", ""

    def run(self) -> Report:
        report = Report()
        for name, headers in self.attackers.items():
            truth = discover(self.client, headers, self.admin_headers)
            leak_codes = truth.foreign_codes()
            for kind, category, method, path, body in build_specs(truth, self.margin, self.include_writes):
                no_token = body == "NO_TOKEN"
                status, text, response = self._send(None if no_token else headers, method, path,
                                                    None if no_token else body)
                if category == "query":
                    passed, expected, note = self._judge_query(status, response, truth)
                else:
                    passed, expected = judge(category, status)
                    note = ""
                if category != "control" and any(code in text for code in leak_codes):
                    passed, note = False, "response contains data of another substation"
                if status >= 500:
                    passed, note = False, "server error (HTTP %d)" % status
                if status == 0:
                    note = text
                report.vectors.append(Vector(name, kind, method, path, expected, status, passed, note, category))
                if self.delay:
                    time.sleep(self.delay)
        return report


def _summary(report: Report) -> str:
    lines = ["", "%-14s %-22s %-6s %-34s %-18s %s" % ("attacker", "kind", "method", "path", "expected", "got")]
    for v in report.failed:
        lines.append("FAIL %-9s %-22s %-6s %-34s %-18s %s %s" % (
            v.attacker, v.kind, v.method, v.path[:34], v.expected, v.status, v.note))
    total = len(report.vectors)
    robust_total = sum(1 for v in report.vectors if v.category in ROBUSTNESS_CATEGORIES)
    idor_total = total - robust_total
    lines.append("")
    lines.append("IDOR vectors:       %s (%d/%d passed)" % (
        "PASS" if report.idor_ok else "FAIL", idor_total - len(report.idor_failed), idor_total))
    lines.append("Robustness vectors: %s (%d/%d passed)" % (
        "PASS" if not report.robustness_failed else "FAIL", robust_total - len(report.robustness_failed), robust_total))
    lines.append("RESULT: %s (%d/%d vectors passed)" % (
        "PASS" if report.ok else "FAIL", total - len(report.failed), total))
    return "\n".join(lines)


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="IDOR fuzzer for GridGuard (cross-substation access)")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--attacker-token", action="append", default=[],
                        help="token of a regular user; repeat for users of other substations")
    parser.add_argument("--admin-token", default=os.getenv("FUZZ_ADMIN_TOKEN"))
    parser.add_argument("--include-writes", action="store_true")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--margin", type=int, default=5, help="ids to try beyond the highest known id")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between requests")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--report", help="write the full result as JSON")
    parser.add_argument("--ignore-robustness", action="store_true",
                        help="exit 0 when only the malformed-id (robustness) vectors fail")
    args = parser.parse_args(argv)

    host = urlparse(args.base_url).hostname or ""
    if host not in LOCAL_HOSTS and not args.allow_remote:
        print("Refusing to fuzz %s. Use --allow-remote only on a system you are authorized to test." % host)
        return 2
    tokens = list(args.attacker_token) or [t for t in os.getenv("FUZZ_ATTACKER_TOKEN", "").split(",") if t]
    if not tokens:
        print("Give at least one --attacker-token (or FUZZ_ATTACKER_TOKEN).")
        return 2
    try:
        import httpx
    except ImportError:
        print("httpx is required: pip install httpx")
        return 2

    attackers = {"attacker%d" % (i + 1): {"Authorization": "Bearer " + t} for i, t in enumerate(tokens)}
    admin = {"Authorization": "Bearer " + args.admin_token} if args.admin_token else None
    with httpx.Client(base_url=args.base_url, timeout=args.timeout) as client:
        try:
            report = IdorFuzzer(client, attackers, admin, args.include_writes, args.margin, args.delay).run()
        except (FuzzError, httpx.HTTPError) as exc:
            print("Run is invalid: %s" % exc)
            return 2
    print(_summary(report))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump(report.to_dict(), handle, indent=2)
        print("Report written to %s" % args.report)
    return 0 if (report.idor_ok if args.ignore_robustness else report.ok) else 1


if __name__ == "__main__":
    sys.exit(main())