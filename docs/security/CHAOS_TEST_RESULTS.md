# Chaos Engineering & Network Resilience Test Report

Sprint 6 | Lane 6 & 7 (AI Security & DevSecOps) | Owner: Student 7

## 1. Objective

Show that the offline-first mobile delta sync and the MQTT telemetry client keep
**100% of their data** (zero loss) while the network drops packets, adds latency, or
disappears completely, and that the test harness leaves nothing behind on exit.

## 2. Method

| Item | Choice |
|---|---|
| Fault injection | Packet loss with `iptables` (`-m statistic --mode random`), latency/jitter with `tc qdisc netem` |
| Loss range | 5%, 10%, 20%, 30%, 50% (both directions) plus a 100% blackout |
| Latency | 200 ms (+/-50), 800 ms (+/-200), 300 ms (3G), 500 ms (combined with 50% loss) |
| Isolation | Faults are applied **inside one Docker container** (`chaos-client`) on an `internal` Docker network. The host is never touched. The tool refuses to run on host-network containers or without a target container. |
| Cleanup | Context manager + `atexit` + SIGINT/SIGTERM handlers remove the `CHAOS_SIM` iptables chain, its jump rules, and the root qdisc. `clear` can be re-run to purge leftovers. `verify` checks that the namespace is clean. |
| Workloads | (a) MQTT telemetry: SQLite outbox, QoS 1, retry with exponential backoff. (b) Offline delta sync: SQLite change log, batches pushed until acknowledged, idempotent server. |
| Server side | Counts how many times each message id was delivered, so duplicates and losses are measured at the receiver. |

Files: `security-tools/chaos/network_drop_simulator.py`, `chaos_profiles.json`,
`chaos_workload.py`, `lab/` (Docker Compose lab), `scripts/simulate_grid_blackout.sh`,
`tests/chaos/test_network_resilience.py`.

> Note: the repository did not yet contain a mobile delta-sync engine, so the workloads above are
> reference implementations of the two patterns, written against small `Transport` / `SyncTransport`
> interfaces. The team's real clients can be plugged into the same harness.

## 3. Metrics

| Metric | Definition |
|---|---|
| Time to Reconnect, `reconnect_s` | Seconds from fault removal to the first MQTT `connected` event. `n/a` means the client never lost its connection (low loss, or latency only). |
| Time to Reconnect, `first_delivery_s` | Seconds from fault removal to the first acknowledged delivery. `n/a` means the workload had already finished before the fault was removed, so nothing was left to measure. |
| Duplicate count | Sum over ids of (times delivered - 1), counted at the receiver. Expected with at-least-once delivery: a lost acknowledgement makes the client retry a message the server already has. |
| Data loss rate | `(sent - delivered unique) / sent * 100`. Target: exactly 0%. |

## 4. Acceptance criteria and status

| Criterion | How it is checked | Status |
|---|---|---|
| 5-50% loss and latency profiles exist | profile tests and loss bound tests | Passing |
| Zero data loss, MQTT and sync | zero-loss tests for every loss profile, blackout test | Passing |
| TTR, duplicates, loss measured | `compute_metrics`, `time_to_reconnect`, metric unit tests | Passing |
| Isolated namespace, host untouched | refusal tests (host network, no container) | Passing |
| Rules and qdiscs removed on exit | cleanup tests (exception, partial failure, idempotency, atexit) | Passing |
| No SQLite corruption after abrupt kill | process killed with no cleanup, then `PRAGMA integrity_check` | Passing |
| Same checks with real tc/iptables | `CHAOS_DOCKER=1 pytest -m docker` | Passing (6 of 6 profiles) |

Full suite: 51 tests passed (45 offline tests + 6 Docker lab scenarios).

## 5. Results: in-process fault model

A seeded, deterministic model (simulated clock, 300 messages per channel). It validates the retry,
outbox and idempotency logic. It is **not** a measurement of real kernel packet loss; see section 6 for that.

| Profile | Loss % | MQTT lost | MQTT duplicates | Sync lost | Sync duplicates |
|---|---|---|---|---|---|
| baseline | 0 | 0 | 0 | 0 | 0 |
| loss_5 | 5 | 0 | 17 | 0 | 0 |
| loss_10 | 10 | 0 | 45 | 0 | 70 |
| loss_20 | 20 | 0 | 73 | 0 | 100 |
| loss_30 | 30 | 0 | 150 | 0 | 130 |
| loss_50 | 50 | 0 | 293 | 0 | 240 |
| latency_200 | 0 | 0 | 0 | 0 | 0 |
| latency_800 | 0 | 0 | 0 | 0 | 0 |
| mobile_3g | 10 | 0 | 45 | 0 | 70 |
| congested_50 | 50 | 0 | 293 | 0 | 240 |
| grid_blackout | 100 | 0 | 0 | 0 | 0 |

## 6. Results: Docker lab with real tc and iptables

Measured inside the isolated Docker lab (broker, collector and client containers) with real `iptables`
and `tc` rules applied to the client container.

#### MQTT telemetry publishing

| Profile | Loss % | Delay ms | Sent | Delivered | Lost | Duplicates | Loss % (data) | TTR reconnect s | TTR first delivery s |
|---|---|---|---|---|---|---|---|---|---|
| baseline | 0 | 0 | 200 | 200 | 0 | 0 | 0 | n/a | 0.07 |
| loss_5 | 5 | 0 | 200 | 200 | 0 | 0 | 0 | n/a | n/a |
| loss_30 | 30 | 0 | 200 | 200 | 0 | 6 | 0 | n/a | 1.191 |
| loss_50 | 50 | 0 | 200 | 200 | 0 | 7 | 0 | n/a | 0.01 |
| mobile_3g | 10 | 300 | 200 | 200 | 0 | 0 | 0 | n/a | 0.004 |
| grid_blackout | 100 | 0 | 200 | 200 | 0 | 3 | 0 | 0.317 | 0.328 |

#### Offline delta sync

| Profile | Loss % | Delay ms | Sent | Delivered | Lost | Duplicates | Loss % (data) | TTR reconnect s | TTR first delivery s |
|---|---|---|---|---|---|---|---|---|---|
| baseline | 0 | 0 | 200 | 200 | 0 | 0 | 0 | n/a | 0.015 |
| loss_5 | 5 | 0 | 200 | 200 | 0 | 0 | 0 | n/a | n/a |
| loss_30 | 30 | 0 | 200 | 200 | 0 | 1 | 0 | n/a | n/a |
| loss_50 | 50 | 0 | 200 | 200 | 0 | 10 | 0 | n/a | n/a |
| mobile_3g | 10 | 300 | 200 | 200 | 0 | 10 | 0 | n/a | n/a |
| grid_blackout | 100 | 0 | 200 | 200 | 0 | 0 | 0 | n/a | 0.007 |

#### Integrity and cleanup

| Profile | Passed | SQLite integrity | Cleanup verified |
|---|---|---|---|
| baseline | PASS | outbox=ok, local_store=ok | 1 |
| loss_5 | PASS | outbox=ok, local_store=ok | 1 |
| loss_30 | PASS | outbox=ok, local_store=ok | 1 |
| loss_50 | PASS | outbox=ok, local_store=ok | 1 |
| mobile_3g | PASS | outbox=ok, local_store=ok | 1 |
| grid_blackout | PASS | outbox=ok, local_store=ok | 1 |

How to reproduce:

```bash
# one scenario end to end (blackout)
bash scripts/simulate_grid_blackout.sh

# the full matrix, saving the raw results
CHAOS_DOCKER=1 CHAOS_RESULTS_OUT=chaos-results/docker.json python -m pytest tests/chaos -m docker -v
```

## 7. Findings

- No data was lost in any scenario, in either channel, including 50% loss and a total blackout.
- Duplicates appear only when packets are lost, because a lost acknowledgement makes the client retry a
&#x20; message the receiver already stored. The receiver is idempotent, so duplicates are counted and never
&#x20; applied twice.
- SQLite integrity checks returned `ok` after every run, and the isolation and cleanup checks passed.

## 8. Operating notes

- If the kernel lacks the iptables `statistic` match, the injector automatically falls back to `netem`
&#x20; loss with the same percentage and records a note in the result.
- Latency is injected on the egress of the target container (the usual netem model); loss is applied to
&#x20; both ingress and egress.
- The lab broker is Mosquitto without TLS because the tests target transport resilience. To test the
&#x20; production EMQX mTLS broker, point `--mqtt-host` / `--mqtt-port` at it.
- Emergency cleanup: `python security-tools/chaos/network_drop_simulator.py clear --container chaos-client`
