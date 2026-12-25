#!/usr/bin/env bash
# GridGuard - Sprint 6 / Lane 7: host firewall (DOCKER-USER) + network-drop simulation harness.
#
# Companion of deployments/networks/docker-compose.security.yml (fixed IPs, 5 bridge subnets).
# Docker already isolates bridge networks from each other, but it (a) ACCEPTs every published port from
# every other bridge, (b) lets every container reach the internet, (c) leaves EMQX Erlang ports
# 4370/5369 open to anything on the broker's network. This script closes those gaps with a
# default-deny policy for 172.30.0.0/16 placed first in the DOCKER-USER chain.
#
# Usage (run as root on the Docker host / VPS, AFTER `docker compose ... up -d`):
#   sudo ./iptables_rules.sh apply            install the least-privilege policy (idempotent)
#   sudo ./iptables_rules.sh status           show the chain with packet counters
#   sudo ./iptables_rules.sh remove           remove the policy again
#   ./iptables_rules.sh --dry-run apply       print the rules, change nothing (no root needed)
#   ./iptables_rules.sh --via-container apply Docker Desktop / WSL2: run inside the Docker VM's netns
#
# Network-drop simulation (works on any container, needs only the docker CLI; used by the pytest suite):
#   ./iptables_rules.sh netsim --container NAME outage            100% loss both directions
#   ./iptables_rules.sh netsim --container NAME loss 30           30% random packet loss
#   ./iptables_rules.sh netsim --container NAME [--peer IP] clear remove all simulated faults
#
# Options: --ext-if IFACE (default: interface of the default route)

set -euo pipefail

SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
CHAIN="GG-ISOLATION"
DRY_RUN=0
VIA_CONTAINER=0
EXT_IF="${EXT_IF:-}"
ORIG_ARGS=("$@")

# ---- topology: MUST match deployments/networks/docker-compose.security.yml ----------------------
NET_ALL="172.30.0.0/16"
CADDY=172.30.10.2;   WEB=172.30.10.3;     BACKEND_EDGE=172.30.10.4
POSTGRES=172.30.20.2;                      BACKEND_DB=172.30.20.4
EMQX=172.30.30.2;    CRL=172.30.30.3;     BACKEND_MQTT=172.30.30.4
AI=172.30.40.2;                            BACKEND_AI=172.30.40.4
REDIS=172.30.50.2;   AI_CACHE=172.30.50.3; BACKEND_CACHE=172.30.50.4
PUBLISHED_TCP="80 443 8883"
PUBLISHED_UDP="443"

usage() { sed -n '2,26p' "$SCRIPT" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

ipt() {
  if [[ $DRY_RUN == 1 ]]; then echo "iptables $*"; else iptables "$@"; fi
}

detect_ext_if() {
  [[ -n "$EXT_IF" ]] && return 0
  EXT_IF="$(ip route show default 2>/dev/null | awk '/default/ {print $5; exit}')" || true
  EXT_IF="${EXT_IF:-eth0}"
}

allow() {  # allow <proto> <src> <dst> <port> <comment_without_spaces>
  ipt -A "$CHAIN" -s "$2" -d "$3" -p "$1" --dport "$4" -m comment --comment "$5" -j ACCEPT
}

egress() {  # egress <proto> <src> <ports,comma> <comment>
  ipt -A "$CHAIN" -s "$2" ! -d "$NET_ALL" -p "$1" -m multiport --dports "$3" -m comment --comment "$4" -j ACCEPT
}

apply() {
  detect_ext_if
  if [[ $DRY_RUN == 1 ]]; then
    echo "# external interface: $EXT_IF"
    echo "iptables -N $CHAIN   # or flush it if it already exists"
  else
    iptables -N "$CHAIN" 2>/dev/null || iptables -F "$CHAIN"
  fi

  ipt -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

  # 1) container -> container, one rule per real dependency (least privilege)
  allow tcp "$CADDY"          "$WEB"          3000 caddy_to_web
  allow tcp "$CADDY"          "$BACKEND_EDGE" 8000 caddy_to_api
  allow tcp "$WEB"            "$BACKEND_EDGE" 8000 web_to_api
  allow tcp "$BACKEND_AI"     "$AI"           8001 api_to_ai
  allow tcp "$BACKEND_DB"     "$POSTGRES"     5432 api_to_postgres
  allow tcp "$BACKEND_CACHE"  "$REDIS"        6379 api_to_redis
  allow tcp "$AI_CACHE"       "$REDIS"        6379 ai_to_redis
  allow tcp "$BACKEND_MQTT"   "$EMQX"         1883 api_to_mqtt_plain
  allow tcp "$BACKEND_MQTT"   "$EMQX"         8883 api_to_mqtt_tls
  allow tcp "$EMQX"           "$CRL"          8888 broker_to_crl
  # NOT allowed on purpose: anything to EMQX 4370/5369 (Erlang distribution/RPC), 18083 (dashboard),
  # ai-service -> postgres/emqx, web -> postgres/redis/emqx, caddy -> anything except web/backend.

  # 2) outbound internet: only what a service really needs
  egress tcp "$CADDY" "80,443" caddy_acme_and_upstream
  egress udp "$CADDY" "443"    caddy_http3
  egress tcp "$AI"    "443"    ai_llm_providers
  egress udp "$CADDY" "53"     caddy_dns
  egress udp "$AI"    "53"     ai_dns
  egress tcp "$CADDY" "53"     caddy_dns_tcp
  egress tcp "$AI"    "53"     ai_dns_tcp

  # 3) inbound from the internet: only the published ports (matched on the ORIGINAL destination port)
  for p in $PUBLISHED_TCP; do
    ipt -A "$CHAIN" -i "$EXT_IF" -d "$NET_ALL" -p tcp -m conntrack --ctorigdstport "$p" -m comment --comment "public_tcp_$p" -j ACCEPT
  done
  for p in $PUBLISHED_UDP; do
    ipt -A "$CHAIN" -i "$EXT_IF" -d "$NET_ALL" -p udp -m conntrack --ctorigdstport "$p" -m comment --comment "public_udp_$p" -j ACCEPT
  done

  # 4) default deny, with a rate-limited log line for east-west attempts
  ipt -A "$CHAIN" -s "$NET_ALL" -d "$NET_ALL" -m limit --limit 5/min -j LOG --log-prefix "GG-DENY-EASTWEST "
  ipt -A "$CHAIN" -s "$NET_ALL" -d "$NET_ALL" -j DROP
  ipt -A "$CHAIN" -s "$NET_ALL" '!' -d "$NET_ALL" -j DROP
  ipt -A "$CHAIN" -i "$EXT_IF" -d "$NET_ALL" -j DROP
  ipt -A "$CHAIN" -j RETURN

  if [[ $DRY_RUN == 1 ]]; then
    echo "iptables -I DOCKER-USER 1 -j $CHAIN"
  else
    iptables -C DOCKER-USER -j "$CHAIN" 2>/dev/null || iptables -I DOCKER-USER 1 -j "$CHAIN"
    echo "GridGuard isolation policy installed in DOCKER-USER -> $CHAIN (external interface: $EXT_IF)"
  fi
}

remove() {
  while iptables -C DOCKER-USER -j "$CHAIN" 2>/dev/null; do iptables -D DOCKER-USER -j "$CHAIN"; done
  iptables -F "$CHAIN" 2>/dev/null || true
  iptables -X "$CHAIN" 2>/dev/null || true
  echo "GridGuard isolation policy removed"
}

status() { iptables -L "$CHAIN" -n -v --line-numbers; }

# ---- network drop simulation -----------------------------------------------------------------
# Applies iptables faults INSIDE the network namespace of a running container by joining it with a
# throw-away alpine container (so no image change and no capability on the target is needed).
netsim() {
  local container="" peer="" action="" arg=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --container) container="$2"; shift 2 ;;
      --peer) peer="$2"; shift 2 ;;
      outage|clear) action="$1"; shift ;;
      loss) action="loss"; arg="${2:?loss needs a percentage}"; shift 2 ;;
      *) echo "netsim: unknown argument $1" >&2; exit 2 ;;
    esac
  done
  [[ -n "$container" && -n "$action" ]] || usage 2
  local prob="1.0"
  if [[ "$action" == "loss" ]]; then prob="$(awk -v p="$arg" 'BEGIN{printf "%.4f", p/100}')"; fi
  local peer_in="" peer_out=""
  [[ -n "$peer" ]] && { peer_in="-s $peer"; peer_out="-d $peer"; }

  docker image inspect gg-netsim:latest >/dev/null 2>&1 || \
    printf 'FROM alpine:3.20\nRUN apk add --no-cache iptables\n' | docker build -q -t gg-netsim:latest - >/dev/null
  docker run --rm --cap-add NET_ADMIN --network "container:${container}" \
    -e ACTION="$action" -e PROB="$prob" -e PEER_IN="$peer_in" -e PEER_OUT="$peer_out" \
    gg-netsim:latest sh -c '
      set -e
      for c in IN OUT; do iptables -N GG-NETSIM-$c 2>/dev/null || true; iptables -F GG-NETSIM-$c; done
      iptables -C INPUT  -j GG-NETSIM-IN  2>/dev/null || iptables -I INPUT  1 -j GG-NETSIM-IN
      iptables -C OUTPUT -j GG-NETSIM-OUT 2>/dev/null || iptables -I OUTPUT 1 -j GG-NETSIM-OUT
      case "$ACTION" in
        outage) iptables -A GG-NETSIM-IN  $PEER_IN  -j DROP
                iptables -A GG-NETSIM-OUT $PEER_OUT -j DROP ;;
        loss)   iptables -A GG-NETSIM-IN  $PEER_IN  -m statistic --mode random --probability "$PROB" -j DROP
                iptables -A GG-NETSIM-OUT $PEER_OUT -m statistic --mode random --probability "$PROB" -j DROP ;;
        clear)  : ;;
      esac
      echo "netsim $ACTION applied (chains GG-NETSIM-IN/OUT)"'
}

# ---- argument parsing --------------------------------------------------------------------------
CMD=""
REST=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --via-container) VIA_CONTAINER=1; shift ;;
    --ext-if) EXT_IF="$2"; shift 2 ;;
    -h|--help) usage 0 ;;
    *) if [[ -z "$CMD" ]]; then CMD="$1"; else REST+=("$1"); fi; shift ;;
  esac
done
[[ -n "$CMD" ]] || usage 2

if [[ "$CMD" == "netsim" ]]; then netsim "${REST[@]}"; exit 0; fi

if [[ $VIA_CONTAINER == 1 && "${GG_IN_CONTAINER:-0}" != 1 ]]; then
  # Docker Desktop / WSL2: the DOCKER-USER chain lives in the engine VM, so enter its network namespace.
  exec docker run --rm --privileged --net=host -e GG_IN_CONTAINER=1 -e EXT_IF="$EXT_IF" \
    -v "$SCRIPT:/gg.sh:ro" alpine:3.20 sh -c 'apk add -q bash iptables >/dev/null 2>&1 && bash /gg.sh "$@"' _ "${ORIG_ARGS[@]//--via-container/}"
fi

if [[ $DRY_RUN == 0 && $EUID -ne 0 ]]; then echo "run as root (sudo), or use --dry-run / --via-container" >&2; exit 1; fi

case "$CMD" in
  apply) apply ;;
  remove) remove ;;
  status) status ;;
  *) usage 2 ;;
esac