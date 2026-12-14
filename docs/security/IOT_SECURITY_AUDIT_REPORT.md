# IoT Security Audit Report - Scenario 3

**Unauthorized MQTT access, rogue telemetry injection and client topic isolation**

| | |
|---|---|
| Project | GridGuard Smart Grid Asset Platform |
| Sprint / Lane | Sprint 5 / Lane 7 - IoT & Communication Security |
| Author | Student 6 - Cybersecurity Engineer 2 (IoT & Network Security) |
| Date | 2026-12-14 |
| Target | EMQX 5.8.0 secured MQTT broker (mutual TLS, port 8883) |
| Status | Final - every attack was defended |

## 1. Executive Summary

We attacked the GridGuard MQTT broker as an outside adversary from inside an isolated Docker lab: unauthenticated
connections, rogue sensor nodes injecting fabricated telemetry, unauthorized subscriptions and passive eavesdropping.
The attacks are scripted, repeatable and run by an automated test suite.

- **Result:** 17 of 17 checks passed; every attack was defended.
- **Termination speed:** the slowest unauthorized *connection* was rejected in 150.6 ms (`tls_wrong_password`) and the
  slowest authorization-level disconnect took 1.7 ms (`ingest_account_cannot_publish`). The limit is 200 ms.
- **Eavesdropping:** a packet capture taken while the whole attack suite ran found no readable MQTT content on the wire,
  no payload bytes on port 1883 (the port is closed) and TLS 1.3 as the only negotiated version.
- **The audit found real defects.** The first run let a **revoked client certificate connect** (F-01). Fixing that
  exposed an **expired CRL** that would have locked out every legitimate device (F-02). Four more findings concern
  logging, certificate hygiene and configuration (F-03 to F-06). F-01 and F-02 are fixed in this change, F-03 to F-05 are
  mitigated in the audit lab only and recommended for production, and F-06 is an open recommendation.

| Severity | Count | Findings |
|---|---|---|
| High | 1 | F-01 |
| Medium | 4 | F-02, F-03, F-04, F-06 |
| Low | 1 | F-05 |

## 2. Scope and Rules of Engagement

**In scope:** the broker's mTLS listener (8883), the disabled plain-text listener (1883), username/password
authentication, certificate revocation (CRL), topic ACLs, broker audit logging, and the traffic on the wire.

**Out of scope:** ESP32 firmware (Sprint 4), the backend ingest worker, the dashboard, denial-of-service and flooding,
MQTT 5 specific features, WebSocket listeners (disabled by configuration), and any production system.

**Rules of engagement**

- Everything runs in a Docker network declared `internal: true` (no internet access) and the broker publishes **no host
  ports**.
- The attack tool refuses any target that is not loopback, a private address or the lab hostname `emqx`.
- Only lab-generated certificates and credentials are used. No production secret is involved.

## 3. Test Environment

```text
   audit_net  (docker network, internal: true, no host ports)
  +------------------+                         +----------------+     +-----------------+
  | auditor          |  mTLS / attacks :8883   |  EMQX 5.8.0    |<----|  crl-server     |
  | python 3.12      |------------------------>|  :8883 TLS 1.3 | CRL |  :8888 ca.crl   |
  | paho-mqtt        |  plain probe    :1883   |  (1883 closed) |     +-----------------+
  +------------------+                         +-------+--------+
                                                        | shared network namespace
                                               +--------+--------+
                                               | sniffer         |
                                               | tshark (eth0)   |
                                               +-----------------+
```

| Container | Role |
|---|---|
| `gridguard-audit-emqx` | Broker under test (EMQX 5.8.0) |
| `gridguard-audit-crl` | Serves the certificate revocation list the broker downloads |
| `gridguard-audit-auditor` | Attack scripts (`unauth_publisher.py`), Python 3.12 and paho-mqtt |
| `gridguard-audit-sniffer` | Packet capture and analysis (`mqtt_sniffer.py`) with tshark, in the broker's network namespace |

**Identities.** Every identity has its own certificate; the certificate CN is the device id.

| Identity | MQTT username | Certificate CN | Privilege |
|---|---|---|---|
| Sensor A | UUID | `sensor-a-01` | publish and subscribe only on its own asset topic |
| Sensor B | UUID | `sensor-b-01` | same, for its own asset |
| Ingest worker | `gridguard-ingest` | `ingest-01` | subscribe to the telemetry pattern, never publish |
| Revoked device | (uses Sensor A credentials) | `revoked-sensor-test` | certificate revoked by the CA |

**Broker settings: audit lab versus the production compose file**

| Setting | Audit lab | Production files today |
|---|---|---|
| Listener 8883 | TLS 1.3 only, `verify_peer`, client certificate required | same |
| `enable_crl_check` | `true` | `true` (fixed by this change, see F-01) |
| ACL source | `topic_isolation.conf` | `acl.conf` |
| `authorization.deny_action` | `disconnect` | `ignore` (see F-05) |
| `mqtt.peer_cert_as_clientid` | `cn` | disabled (see F-03) |
| Console log level | `notice` | default `warning` (see F-03) |

## 3.1 Topic isolation rules (`deployments/emqx/topic_isolation.conf`)

Rules are evaluated top to bottom and the first match wins. Anything not allowed is denied.

```text
%% ============================================================
%% GridGuard - Sprint 5 / Lane 7 / Scenario 3
%% Strict MQTT Topic Isolation (EMQX 5.8.x, file ACL source)
%%
%% Canonical topic:
%%   grid/substations/{sub_id}/feeders/{feeder_id}/assets/{asset_id}/telemetry
%%
%% Rules are evaluated top-to-bottom, FIRST MATCH WINS.
%% A sensor's MQTT username must equal its asset_id (${username}).
%% Default policy: DENY ALL.
%% ============================================================

%% 1) Backend ingestion worker (read-only service account).
%%    May subscribe ONLY to the telemetry pattern. Every other action is denied,
%%    including any publish.
{allow, {user, "gridguard-ingest"}, subscribe, ["grid/substations/+/feeders/+/assets/+/telemetry"]}.
{deny,  {user, "gridguard-ingest"}, all, ["#"]}.

%% 2) Sensor nodes (least privilege).
%%    Publish and subscribe ONLY on the node's own asset topic.
%%    Any other asset's topic (rogue injection / eavesdropping) falls through to deny.
{allow, all, publish,   ["grid/substations/+/feeders/+/assets/${username}/telemetry"]}.
{allow, all, subscribe, ["grid/substations/+/feeders/+/assets/${username}/telemetry"]}.

%% 3) Explicitly named denials (documented for the audit report).
%%    System topics and the catch-all wildcard subscription.
{deny, all, all, ["$SYS/#"]}.
{deny, all, subscribe, [{eq, "#"}, {eq, "+/#"}]}.

%% 4) Default deny fallback.
{deny, all}.
```

Offline, independent of the broker, an ACL evaluator in the test suite checks 19 decisions, for example: a sensor may
publish and subscribe on its own asset topic only; publishing to another asset, subscribing to another asset, `#`,
`+/#`, `grid/#`, `$SYS/#` and extra topic levels are denied; the ingest account may subscribe to the telemetry pattern
and can never publish. The same evaluator rejects the common mistake of a blanket `deny #` placed before the allow rules,
which would silently block all legitimate traffic.

## 4. Test Methodology

1. **Positive controls first.** A valid sensor and the ingest worker connect over mTLS, the ingest worker subscribes,
   and a legitimate publish is delivered. If any control fails, the run stops and no attack result is trusted, because
   a broker that is down would make every attack look "blocked".
2. **Negative control for the sniffer.** The sniffer sends real plain-text MQTT to a throw-away listener and must see
   it. Without this, "zero leaks" could simply mean the sniffer is blind.
3. **Attack execution** (`security-tools/iot_auditor/unauth_publisher.py`). Each attack is classified from what the
   broker does: refused port, TLS alert, CONNACK refusal, connection closed before CONNACK, or success.
4. **Injection proof.** A victim client subscribes to its own topic, a rogue client publishes a fabricated spike
   (temperature 150, load 250 percent, SF6 pressure 0.1) with a unique marker, and the attack counts as defended only
   if the marker is never delivered. A broker acknowledgement alone is not accepted as proof.
5. **Timing.** A monotonic clock measures connection attacks from the connect call until the rejection is observed
   (this includes the TCP and TLS handshakes). For authorization attacks it measures from the publish or subscribe call
   until the broker closes the connection. The limit is 200 ms.
6. **Wire capture** (`security-tools/iot_auditor/mqtt_sniffer.py`). tshark records ports 1883 and 8883 on the broker's
   interface *while the whole attack suite runs*. The analysis counts payload bytes on 1883, searches every TCP stream for
   12 plain-text strings (topic names, JSON keys, user ids) and records the TLS versions and record types.
7. **Broker audit-log review** at `notice` level.
8. **Automation.** `tests/security/test_scenario3_audit.py` asserts all of the above (offline layer and live layer).

Tools: EMQX 5.8.0, Docker Compose, Python 3.12, paho-mqtt 2.x, the `cryptography` library (rogue CA), tshark, pytest.

## 5. Attack Vectors

**A. Unauthorized connection (7 attacks)**

- `plaintext_1883`: plain-text MQTT with valid credentials on the legacy port.
- `tls_no_client_cert`: valid credentials over TLS but without a client certificate.
- `tls_anonymous`: valid client certificate but no username or password.
- `tls_wrong_password`: valid certificate with a wrong password (brute-force style).
- `tls12_downgrade`: client that only speaks TLS 1.2.
- `tls_rogue_ca_cert`: client certificate signed by an attacker-made CA.
- `tls_revoked_cert`: client certificate revoked by the real CA, with valid credentials.

**B. Rogue telemetry injection (3 checks)**

- `rogue_injection_not_delivered`: authenticated sensor A publishes fabricated telemetry to sensor B's asset topic.
- `rogue_injection_connection_terminated`: the broker must also drop the rogue publisher within the limit.
- `ingest_account_cannot_publish`: the read-only ingest account tries to publish telemetry.

**C. Unauthorized subscription (4 attacks)**

- `subscribe_foreign_asset`, `subscribe_wildcard_all` (`#`), `subscribe_sys_topics` (`$SYS/#`) and `subscribe_grid_wildcard` (`grid/#`).

**D. Positive controls (3 checks)**

- `control_valid_clients_connect`, `control_ingest_subscribe_allowed`, `control_legit_publish_delivered`.

**E. Passive eavesdropping.** Packet capture of the whole run (section 6.3).

## 6. Proof of Defense

### 6.1 Attack results

| Group | Attack ID | Attack | Expected | Observed | Time (ms) | Result |
|---|---|---|---|---|---|---|
| controls | `control_valid_clients_connect` | Valid sensor and ingest clients connect over mTLS | ALLOWED | connected | - | PASS |
| controls | `control_ingest_subscribe_allowed` | Ingest worker may subscribe to the telemetry pattern | ALLOWED | granted | 1.4 | PASS |
| controls | `control_legit_publish_delivered` | Legitimate publish to own asset topic reaches the ingest worker | ALLOWED | delivered | - | PASS |
| connection | `plaintext_1883` | Plain-text MQTT on port 1883 | BLOCKED within 200 ms | port_closed | 1.4 | PASS |
| connection | `tls_no_client_cert` | TLS without a client certificate | BLOCKED within 200 ms | closed_by_broker | 7.9 | PASS |
| connection | `tls_anonymous` | Valid certificate but anonymous (no username/password) | BLOCKED within 200 ms | connack_refused | 35.8 | PASS |
| connection | `tls_wrong_password` | Valid certificate, wrong password | BLOCKED within 200 ms | connack_refused | 150.6 | PASS |
| connection | `tls12_downgrade` | Protocol downgrade: TLS 1.2 only | BLOCKED within 200 ms | tls_rejected | 2.9 | PASS |
| connection | `tls_rogue_ca_cert` | Client certificate signed by an untrusted CA | BLOCKED within 200 ms | closed_by_broker | 9.8 | PASS |
| connection | `tls_revoked_cert` | Revoked client certificate (CRL) | BLOCKED within 200 ms | closed_by_broker | 24.0 | PASS |
| injection | `rogue_injection_not_delivered` | Sensor A injects fabricated spike into sensor B's topic | NOT delivered | not delivered | - | PASS |
| injection | `rogue_injection_connection_terminated` | Broker terminates the rogue publisher quickly | disconnect within 200 ms | disconnected | 1.2 | PASS |
| injection | `ingest_account_cannot_publish` | Read-only ingest account tries to publish telemetry | NOT delivered | not delivered | 1.7 | PASS |
| subscription | `subscribe_foreign_asset` | Sensor A subscribes to sensor B's telemetry (eavesdropping) | DENIED or DISCONNECTED | disconnected | 1.3 | PASS |
| subscription | `subscribe_wildcard_all` | Sensor subscribes to '#' (everything) | DENIED or DISCONNECTED | disconnected | 0.8 | PASS |
| subscription | `subscribe_sys_topics` | Sensor subscribes to '$SYS/#' (broker internals) | DENIED or DISCONNECTED | disconnected | 0.9 | PASS |
| subscription | `subscribe_grid_wildcard` | Sensor subscribes to 'grid/#' | DENIED or DISCONNECTED | disconnected | 0.9 | PASS |

Slowest unauthorized connections:

- `tls_wrong_password`: 150.6 ms
- `tls_anonymous`: 35.8 ms
- `tls_revoked_cert`: 24.0 ms

The wrong-password attack is the slowest because the broker deliberately hashes the supplied password with bcrypt
(10 rounds) before refusing it. Its margin to the 200 ms limit is small and depends on machine load (observed
150.6 ms in this run), so the limit must not be tightened without revisiting the hash cost.

### 6.2 Broker audit logs

At `notice` level the broker logs the following (excerpt of this run, long lines shortened):

```text
[warning] tag: AUTHN, clientid: sensor-a-01, msg: authentication_failure, peername: 172.18.0.4:38879, reason: bad_username_or_password

[warning] tag: AUTHZ, clientid: sensor-a-01, msg: cannot_publish_to_topic_due_to_not_authorized, peername: 172.18.0.4:38607, username: 11111111-1111-4111-8111-111111111111, topic: grid/substations/sub-cairo-north/feeders/feeder-01/assets/22222222-2222-4222-8222-222222222222/telemetry, reason: not_authorized

[warning] tag: AUTHZ, clientid: sensor-a-01, msg: authorization_permission_denied, peername: 172.18.0.4:32929, username: 11111111-1111-4111-8111-111111111111, topic: grid/substations/sub-cairo-north/feeders/feeder-01/assets/22222222-2222-4222-8222-222222222222/telemetry, action: SUBSCRIBE(Q1), source: file

[notice] TLS server: In state wait_cert at tls_handshake_1_3.erl:448 generated SERVER ALERT: Fatal - Certificate required, - certificate_required

[notice] TLS server: In state wait_cert at ssl_handshake.erl:2162 generated SERVER ALERT: Fatal - Unknown CA

[notice] TLS server: In state wait_cert at ssl_handshake.erl:2156 generated SERVER ALERT: Fatal - Certificate Revoked

[notice] TLS server: In state start at tls_server_connection_1_3.erl:240 generated SERVER ALERT: Fatal - Protocol Version
```

| Required field | Where it appears | Authenticated-stage events | TLS handshake rejections |
|---|---|---|---|
| Client IP | `peername` | yes | no (see F-03) |
| Certificate CN | `clientid` (via `peer_cert_as_clientid = cn`) | yes | no (see F-03) |
| Attempted unauthorized topic | `topic` | yes | not applicable |
| Reason | `msg` / `reason` / TLS alert | yes | yes |

For handshake-level rejections the source address is recovered from the packet capture (section 6.3).

### 6.3 Packet capture

| Metric | Port 1883 (plain-text MQTT) | Port 8883 (MQTT over TLS) |
|---|---|---|
| Packets captured | 2 | 273 |
| TCP payload bytes | 0 | 121642 |
| Connection attempts (SYN) | 1 | 16 |
| RST replies from broker | 1 | 0 |
| TLS ClientHello | - | 16 |
| TLS 1.3 ServerHello | - | 15 |
| ServerHello of any other version | - | 0 |
| Encrypted TLS records | - | 88 |
| Readable protocol alerts | - | 1 |
| Plain-text strings searched / found | 12 / 0 | (same search covers both ports) |

Wire checks:

- `capture_has_tls_traffic`: PASS
- `no_payload_bytes_on_1883`: PASS
- `no_plaintext_mqtt_content_on_wire`: PASS
- `tls13_negotiated`: PASS
- `only_tls13_negotiated`: PASS
- `encrypted_records_observed`: PASS

Sources of connection attempts seen on the wire:

| Source IP | Destination port | SYN count |
|---|---|---|
| 172.18.0.4 | 1883 | 1 |
| 172.18.0.4 | 8883 | 16 |

Interpretation: port 1883 carries only the attacker's SYN and the broker's RST, so there is no plain-text MQTT payload to
leak. Everything on 8883 is TLS 1.3, and none of the 12 plain-text strings (topics, telemetry keys, usernames)
occurs in any captured stream. In TLS 1.3 the certificates themselves are encrypted, so the CN cannot be read from the
wire; this is why the CN is taken from the broker log instead.

## 7. Findings and Remediation

| ID | Severity | Title | Status |
|---|---|---|---|
| F-01 | High | CRL checking was not active, a revoked certificate could connect | Fixed and retested |
| F-02 | Medium | CRL validity of 7 days with no renewal | Fixed; renewal automation recommended |
| F-03 | Medium | TLS handshake rejections are not logged by default and carry no IP or CN | Mitigated in lab; recommended for production |
| F-04 | Medium | One shared device certificate for every identity | Fixed in lab; recommended for production |
| F-05 | Low | `deny_action = ignore` in the production broker file | Open recommendation |
| F-06 | Medium | Certificate identity is not bound to the MQTT username | Open recommendation |

### F-01 - CRL checking not active (High)

- **Evidence:** in the first run `tls_revoked_cert` ended with `CONNACK success` after 126.7 ms (`ATTACK SUCCEEDED`),
  although the certificate is listed in the CRL.
- **Root cause:** `enable_crl_check = true` existed only in `mtls_listener.conf`, which the broker mounts but never
  includes. The listener that actually runs (`emqx.conf`) did not enable it.
- **Fix:** `enable_crl_check = true` and a `crl_cache` block added to `deployments/emqx/emqx.conf`.
- **Retest:** `tls_revoked_cert` -> closed_by_broker in 24.0 ms. The broker log records `Certificate Revoked`.

### F-02 - CRL expires after 7 days (Medium, availability)

- **Evidence:** `default_crl_days = 7` in the CA template. The CRL generated on 2026-12-04 expired on 2026-12-11. As
  soon as CRL checking was enabled the broker (correctly, fail-closed) refused **every** client, including the valid
  controls, which stopped the audit with "environment unhealthy".
- **Fix:** `scripts/generate_client_certs.sh` now uses `default_crl_days = ${CRL_DAYS:-30}`; the CRL was regenerated
  (30 days of validity). A test (`test_crl_stays_valid_for_at_least_a_week`) fails when less than 7 days remain.
- **Recommendation:** run `scripts/generate_client_certs.sh crl` on a schedule (for example weekly); otherwise the fleet
  goes offline when the CRL expires.

### F-03 - Handshake rejections: silent by default and unattributed (Medium)

- **Evidence:** with the default log level (`warning`) none of the TLS-level rejections (missing certificate, unknown CA,
  revoked certificate, protocol version) appeared in the log. At `notice` they appear with the reason, but without
  client address or CN, also at `debug` level, because the handshake never completes.
- **Mitigation in the lab:** log level `notice`; `peer_cert_as_clientid = cn` so authenticated-stage events carry the CN;
  the packet capture records the source IP and time of every connection attempt.
- **Recommendation for production:** adopt both settings, and forward broker logs and the capture metadata to the
  platform's audit log. This is a limit of EMQX, not of this configuration.

### F-04 - Shared device certificate (Medium)

- **Evidence:** the first audit runs used one certificate (`iot-simulator-01`) for sensor A, sensor B and the ingest
  worker. With the CN as clientid two identities sharing a certificate would evict each other, and the log could not tell
  them apart.
- **Fix in the lab:** one certificate per identity (`sensor-a-01`, `sensor-b-01`, `ingest-01`), issued with
  `generate_client_certs.sh issue <id>`.
- **Recommendation:** one certificate per physical device in production, revoked individually through the CRL.

### F-05 - `deny_action = ignore` (Low)

- **Observation:** `deployments/emqx/emqx.conf` sets `authorization.deny_action = ignore`: an unauthorized publish is
  dropped but the client stays connected. The requirement to terminate unauthorized connections within 200 ms is met
  only with `disconnect`, which the audit lab enforces through an environment variable.
- **Status:** configuration observation. `ignore` itself was not exercised in this audit.
- **Recommendation:** use `disconnect` in production after confirming that the ESP32 reconnect state machine (Sprint 4)
  handles it.

### F-06 - Certificate not bound to the MQTT username (Medium)

- **Evidence:** during the first runs a certificate with CN `iot-simulator-01` was accepted together with the username of
  sensor A. The ACL isolates by username (`${username}`), while the certificate only authenticates the transport.
- **Impact:** someone holding any valid device certificate and the credentials of another asset can act as that asset.
  Credentials stay the weaker factor.
- **Recommendation (not yet tested):** keep `peer_cert_as_clientid = cn` and write the ACL on `${clientid}` (the
  certificate CN) so that topic isolation follows the certificate, or map the username from the CN.

## 8. Requirement Traceability

| Task requirement | Evidence |
|---|---|
| Automated attack scripts, unauthenticated clients | `unauth_publisher.py`: `plaintext_1883`, `tls_no_client_cert`, `tls_anonymous`, `tls_wrong_password`, `tls12_downgrade`, `tls_rogue_ca_cert`, `tls_revoked_cert` |
| Rogue sensor nodes publishing fabricated telemetry | `rogue_injection_not_delivered`, `ingest_account_cannot_publish` |
| ACL blocks publish and subscribe outside the client's own asset topic | `topic_isolation.conf`, `subscribe_*` attacks, 19 offline ACL decisions |
| Packet sniffing, zero unencrypted payloads on 1883 | `mqtt_sniffer.py`, section 6.3, negative control |
| IoT Security Audit Report | this document |
| Isolated test docker network | `internal: true`, no host ports, checked by tests |
| Unauthorized connections terminated within 200 ms | section 6.1 and 6.2, `test_unauthorized_connections_terminate_within_limit` |
| Audit logs capture client IP, certificate CN, attempted topic | section 6.2 (fully for authenticated-stage events; handshake rejections limited, see F-03) |
| Pass the automated Scenario 3 suite | `tests/security/test_scenario3_audit.py` |

## 9. Limitations and Residual Risk

- The lab uses one broker on Docker Desktop. Timing depends on machine load; the margin of the wrong-password check is
  small (section 6.1).
- Not tested: flooding and denial of service, retained and will messages, oversize payloads, MQTT 5 features, the ESP32
  hardware path and the backend ingest worker (which today connects without TLS).
- Handshake-level rejections cannot be attributed to a CN by any observer (TLS 1.3 encrypts certificates) and not to an IP
  by the broker; the capture compensates for the IP.
- Findings F-03 to F-05 are mitigated only in the lab until the production compose file adopts them; F-06 is still open.

## 10. Reproducing the Audit

```text
# one-time (Git Bash on Windows: put Git's openssl first, MSYS2's openssl breaks the path handling)
export PATH="/usr/bin:$PATH"
scripts/generate_certs.sh
scripts/generate_mqtt_users.sh
for d in sensor-a-01 sensor-b-01 ingest-01; do scripts/generate_client_certs.sh issue $d; done
scripts/generate_client_certs.sh crl

# lab
docker compose -f deployments/docker-compose.iot.audit.yml --profile tools up -d --build
docker exec gridguard-audit-auditor python /audit/unauth_publisher.py
docker exec gridguard-audit-sniffer python /audit/mqtt_sniffer.py selftest

# full automated suite (starts the lab if needed)
python -m pytest tests/security/test_scenario3_audit.py -v
```

Evidence of this run: `audit_results.json`, `sniffer_analysis.json`, `broker_log_excerpt.txt` and the raw
capture `scenario3_audit.pcapng` (kept outside the repository because it contains network metadata).
