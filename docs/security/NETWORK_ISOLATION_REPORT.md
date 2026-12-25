# GridGuard - Network Isolation & Docker Network Security Audit

**Sprint 6 / Lane 7 - IoT & Communication Security** (Cybersecurity Engineer 2)
**Branch:** `feature/sprint-6-network-isolation`
**Scope:** `docker-compose.prod.yml` production stack (Caddy, web-dashboard, backend, ai-service + embedded ChromaDB, PostgreSQL/PostGIS, Redis, EMQX).

## 1. Summary

| Requirement | Result |
| :--- | :--- |
| Backend, database, MQTT broker and AI service isolated in distinct bridge subnets | Done: 5 bridge subnets (`172.30.10.0/24` ... `172.30.50.0/24`), fixed IPs |
| PostgreSQL 5432 and MQTT 1883 unreachable externally | Done: no host port is published for them; verified by static, live and scan audits |
| Database / vector store without published ports in production | Done: PostgreSQL, Redis, AI service (ChromaDB runs inside it) publish nothing |
| Scenario 3: port scan of EMQX, only TLS 8883 exposed | Pass: full 65535-port scan from a foreign network returns `{8883}` |
| Least-privilege inter-container policy | Done: network membership + `iptables` allow-list (27 rules, default deny) |
| MQTT client reconnects after a 60 s outage | Pass (client configured like the backend ingest worker) |
| Network drop simulation harness (iptables packet loss) | Done: `iptables_rules.sh netsim` and the pytest helper |
| Test suite | 33 tests, all pass (see `docs/security/evidence/pytest_full_run.txt`) |

## 2. Baseline findings (before any change)

Measured on the stock `docker-compose.prod.yml` broker (same image `emqx/emqx:5.8.0`, same environment, no configuration mounted), scanned from another container with nmap 7.95:

| Finding | Evidence |
| :--- | :--- |
| EMQX listens on 1883 (plain), 8883, 8083, 8084 and the dashboard 18083; Erlang distribution 4370 and RPC 5369 are reachable | nmap: 7 open TCP ports |
| Anonymous clients are accepted on both 1883 and 8883 (no username, no password, no client certificate) | probe: `anonymous_connect: ACCEPTED` on both ports; subscribing to a specific topic and to `grid/#` was granted, `#` and `$SYS/#` were denied. Message delivery to the anonymous subscriber was not confirmed by the probe |
| EMQX Erlang cookie is the public default (`emqxsecretcookie`), with port 4370 reachable | config check (value only printed when it is the default) |
| The Sprint 3 `crl-server` served the whole certificate directory over HTTP, including `ca.key`, `server.key` and client private keys | HTTP 200 and `PRIVATE KEY` header for `/ca.key`, `/server.key`, `/clients/sensor-a-01/sensor-a-01.key` |
| `docker-compose.prod.yml` already publishes only Caddy (80/443); the dev compose publishes 1883/5432/6379 on `127.0.0.1` only | rendered compose summary |

Fixes made because of these findings: the security overlay replaces the stock broker with the audited configuration (mTLS, CRL, topic ACL, non-default Erlang cookie from `EMQX_NODE_COOKIE`), the `crl-server` now mounts and serves only `ca.crl` (`/ca.key`, `/server.key`, client keys return 404), and the Erlang/dashboard ports are not opened by any firewall rule.

## 3. Docker network architecture

Overlay: `deployments/networks/docker-compose.security.yml`, used together with the production file:

```bash
docker compose -f docker-compose.prod.yml -f deployments/networks/docker-compose.security.yml up -d --build
```

| Network | Subnet | `internal` | Members (fixed IP) |
| :--- | :--- | :--- | :--- |
| `gg_backend_net` | 172.30.10.0/24 | no | caddy .2, web-dashboard .3, backend .4 |
| `gg_db_net` | 172.30.20.0/24 | **yes** | postgres .2, backend .4 |
| `gg_mqtt_net` | 172.30.30.0/24 | no | emqx .2, crl-server .3, backend .4 |
| `gg_ai_net` | 172.30.40.0/24 | no | ai-service .2, backend .4 |
| `gg_cache_net` | 172.30.50.0/24 | **yes** | redis .2, ai-service .3, backend .4 |

Design decisions:

* The backend is the only multi-homed container (the hub). A compromise of the backend therefore reaches every tier; this is an accepted risk, reduced by the per-port firewall rules in section 6.
* `gg_db_net` and `gg_cache_net` are Docker `internal` networks: the database and Redis have no route to the internet.
* `ai-service` has no route to PostgreSQL or EMQX, and `web-dashboard` has no route to PostgreSQL, Redis or EMQX.
* Only two things are published to the host: Caddy 80/443 (tcp, 443 udp) and the EMQX mTLS port 8883.
* Plain MQTT 1883 stays on `gg_mqtt_net` and is reachable by the backend only. Moving the backend to 8883 with TLS is a recommended follow-up.

## 4. Attack-surface audit (`scripts/audit_ports.sh`)

| Mode | What it checks | Result |
| :--- | :--- | :--- |
| `--static` | renders the compose files and inspects every published port | PASSED |
| `--live` | ports of the running containers of a compose project | PASSED (8 containers; only `127.0.0.1:8883` in the lab) |
| `--scan HOST` | nmap from outside the stack, only allow-listed ports may be open | PASSED with `--ignore 111`, FAILED without it |

The scan also reported port 111. It is `rpcbind` (PID 65) of the Docker engine VM (WSL2): the scan runs with `--network host` inside that VM, no container publishes 111. It is therefore reported as `WARN` through an explicit `--ignore`, not added to the allow-list. The same run without `--ignore` fails, which shows that the audit detects open ports. On a real server use `--allow "22 80 443 8883"` with no `--ignore`.

## 5. Scenario 3 verification (nmap against EMQX)

| Scanner position | Open ports on the broker |
| :--- | :--- |
| Foreign network (attacker), 65535 TCP ports | **8883 only** |
| Stock broker before the change (another container) | 1883, 4370, 5369, 8083, 8084, 8883, 18083 |
| `ai-service` container (hardened lab) | 8883 only among 1883/8883/5432/6379 |
| `backend` container, before firewall | 1883, 4370, 5369, 8883 (8083, 8084 and 18083 are closed because the hardened configuration disables them) |
| `backend` container, after firewall | 1883, 8883 (4370, 5369, 8083, 8084, 18083 filtered) |

## 6. Firewall (`deployments/networks/iptables_rules.sh`)

* Installs the chain `GG-ISOLATION` first in `DOCKER-USER`: established/related traffic, one ACCEPT per real dependency (caddy to web and api, web to api, api to ai, postgres, redis and emqx, ai to redis, emqx to crl-server), minimal egress (Caddy 80/443/443 udp/DNS, AI service 443/DNS), ingress only for published ports 80/443/8883 (matched with `ctorigdstport`), then a rate-limited LOG and default DROP for east-west, outbound and inbound traffic.
* Deliberately not allowed: EMQX 4370/5369 (Erlang), 18083 (dashboard), ai-service to postgres/emqx, web to postgres/redis/emqx.
* Commands: `apply`, `status`, `remove`, `--dry-run apply` (prints the 27 rules), `--via-container` (Docker Desktop / WSL2).

Measured reachability matrix (TCP connect from each container position) after applying the rules, compared with before:

| Target | caddy | web | ai | backend | Before (changed cells) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| caddy:80 | OPEN | filtered | filtered | filtered | web, ai, backend were OPEN or reachable |
| web-dashboard:3000 | OPEN | OPEN | filtered | filtered | backend was OPEN |
| backend:8000 (edge net) | OPEN | OPEN | filtered | OPEN | unchanged |
| backend:8000 (ai net) | filtered | filtered | filtered | OPEN | ai was OPEN |
| ai-service:8001 | filtered | filtered | OPEN | OPEN | unchanged |
| postgres:5432 | filtered | filtered | filtered | OPEN | unchanged |
| redis:6379 | filtered | filtered | OPEN | OPEN | unchanged |
| emqx:1883 | filtered | filtered | filtered | OPEN | unchanged |
| emqx:8883 | filtered | filtered | filtered | OPEN | caddy, web, ai were OPEN |
| emqx:4370 / 5369 | filtered | filtered | filtered | filtered | backend was OPEN |
| emqx:18083 | filtered | filtered | filtered | filtered | backend: closed |
| crl-server:8888 | filtered | filtered | filtered | filtered | backend was OPEN |
| internet 1.1.1.1:443 | OPEN | filtered | OPEN | filtered | web and backend were OPEN |

Rule counters after the run: 4023 packets on the established/related rule, 106 east-west packets dropped, 10 logged with the prefix `GG-DENY-EASTWEST`. Raw output: `docs/security/evidence/firewall_before_after.txt`.

## 7. Network resilience tests

| Test | Result |
| :--- | :--- |
| Full outage (100 % loss, both directions) for 60 s | no traffic during the outage; the MQTT client reconnects and completes publish/subscribe again within 75 s |
| 20 % random packet loss | the client keeps exchanging messages (2 round trips within 60 s) and recovers after the fault is cleared |
| HTTP sync client with retry and exponential backoff under 15 % loss | at least 9 of 10 requests succeed |

The MQTT test client is configured like `backend/src/workers/telemetry_ingest.py`: `reconnect_delay_set(min_delay=1, max_delay=30)`, `connect_async`, `loop_start`, keepalive 30 s. Faults are injected with iptables inside the network namespace of the client container (`iptables_rules.sh netsim`).

## 8. Test suite (`tests/security/test_scenario3_iot.py`)

33 tests in four groups: static topology (6), firewall rules (5), Scenario 3 port scan and reachability (19), network resilience (3).

```bash
pytest tests/security/test_scenario3_iot.py -v
GG_SKIP_OUTAGE=1 pytest tests/security/test_scenario3_iot.py     # skip the 60 s test
```

The lab (`tests/security/netlab/docker-compose.netlab.yml`) keeps the real postgres, redis, EMQX and crl-server containers and replaces the application images with small stand-ins listening on the real ports; it publishes 8883 on `127.0.0.1` only. It needs the git-ignored files created by `scripts/generate_certs.sh` and `scripts/generate_mqtt_users.sh`.

## 9. Limitations and follow-ups

1. The public ingress path to 8883 was not exercised with real external traffic: the lab binds 8883 to loopback, so the counters of the `public_tcp_*` rules are 0. The rules were only checked in `--dry-run`.
2. The broker-to-CRL rule had 0 packets in the measured window, so a CRL refresh under the firewall was not observed. The rule exists, and the broker fetches the CRL at start-up in the lab.
3. The firewall was measured on the Docker Desktop (WSL2) engine VM with the iptables backend, not on the production VPS. Run `sudo ./deployments/networks/iptables_rules.sh apply` there, then `scripts/audit_ports.sh --scan <public-ip> --allow "22 80 443 8883"`. IPv6 is not covered.
4. The web-dashboard has no egress. This is safe only if all API calls come from the browser: the API client modules are imported only by files starting with `use client`, and the code has no `getServerSideProps`, `use server` or route handlers. This check is a text search of the first 3 lines of each file.
5. `HOSTINGER_DEPLOY.md` still launches `docker-compose.prod.yml` alone. Production must use both files (command in section 3) and the `.env` must define `EMQX_NODE_COOKIE` and `MQTT_INGEST_PASS`.
6. The backend uses plain MQTT on the internal network; switching it to TLS 8883 would remove the last plaintext hop.

## 10. Evidence files

* `docs/security/evidence/firewall_before_after.txt` - reachability matrices, nmap, rule counters
* `docs/security/evidence/audit_ports_run.txt` - `--static`, `--live`, `--scan` run
* `docs/security/evidence/audit_ports_scan.txt` - scan with and without `--ignore`
* `docs/security/evidence/pytest_full_run.txt` - full test run