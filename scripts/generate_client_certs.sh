#!/usr/bin/env bash
# GridGuard - Sprint 3 / Lane 7: per-device X.509 client certificate manager (mTLS + CRL)
set -Eeuo pipefail
umask 077
export MSYS_NO_PATHCONV=1   # Git Bash on Windows: stop "/C=EG/..." being treated as a path

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

CERT_DIR="${CERT_DIR:-${REPO_ROOT}/deployments/emqx/certs}"
CLIENT_DIR="${CERT_DIR}/clients"
CA_DB_DIR="${CERT_DIR}/ca_db"

# This URL is embedded in every client cert and is read by the EMQX broker (inside Docker).
CRL_URL="${CRL_URL:-http://crl-server:8888/ca.crl}"
CLIENT_CERT_DAYS="${CLIENT_CERT_DAYS:-365}"

CA_CERT="${CERT_DIR}/ca.crt"
CA_KEY="${CERT_DIR}/ca.key"
CA_CONFIG="${CA_DB_DIR}/openssl_ca.cnf"
CRL_FILE="${CERT_DIR}/ca.crl"

die() {
    echo "[ERROR] $*" >&2
    exit 1
}

log() {
    echo "[INFO] $*"
}

command -v openssl >/dev/null 2>&1 || die "OpenSSL is not installed."

[[ -f "$CA_CERT" ]] || die "CA certificate not found: $CA_CERT (run scripts/generate_certs.sh first)"
[[ -f "$CA_KEY" ]] || die "CA private key not found: $CA_KEY"

[[ "$CLIENT_CERT_DAYS" =~ ^[1-9][0-9]*$ ]] ||
    die "CLIENT_CERT_DAYS must be a positive integer."

[[ "$CRL_URL" == http://* || "$CRL_URL" == https://* ]] ||
    die "CRL_URL must use HTTP or HTTPS."

mkdir -p "$CLIENT_DIR" "$CA_DB_DIR"

# Verify that the existing CA certificate and private key match.
CERT_PUBLIC_KEY="$(openssl x509 -in "$CA_CERT" -pubkey -noout)"
KEY_PUBLIC_KEY="$(openssl pkey -in "$CA_KEY" -pubout)"

[[ "$CERT_PUBLIC_KEY" == "$KEY_PUBLIC_KEY" ]] ||
    die "CA certificate and private key do not match."

openssl x509 -in "$CA_CERT" -checkend 0 -noout >/dev/null ||
    die "CA certificate is expired."

openssl x509 -in "$CA_CERT" -noout -text | grep -q "CA:TRUE" ||
    die "The existing certificate is not a CA certificate."

initialize_database() {
    local index="$CA_DB_DIR/index.txt"
    local serial="$CA_DB_DIR/serial"
    local crlnumber="$CA_DB_DIR/crlnumber"

    if [[ -f "$index" && -f "$serial" && -f "$crlnumber" ]]; then
        return
    fi

    if [[ -e "$index" || -e "$serial" || -e "$crlnumber" ]]; then
        die "Incomplete CA database. Refusing to overwrite existing state."
    fi

    touch "$index"
    printf 'unique_subject = no\n' > "$CA_DB_DIR/index.txt.attr"

    openssl rand -hex 16 |
        tr '[:lower:]' '[:upper:]' > "$serial"

    printf '1000\n' > "$crlnumber"

    log "Initialized certificate database."
}

write_ca_config() {
    mkdir -p "$CA_DB_DIR/newcerts"

    cat > "$CA_CONFIG" <<EOF
[ ca ]
default_ca = CA_default

[ CA_default ]
dir               = ${CA_DB_DIR}
database          = \$dir/index.txt
new_certs_dir     = \$dir/newcerts
certificate       = ${CA_CERT}
private_key       = ${CA_KEY}
serial            = \$dir/serial
crlnumber         = \$dir/crlnumber
default_md        = sha256
default_days      = ${CLIENT_CERT_DAYS}
default_crl_days  = ${CRL_DAYS:-30}
policy            = policy_loose
email_in_dn       = no
copy_extensions   = none
unique_subject    = no
x509_extensions   = client_cert
crl_extensions    = crl_ext

[ policy_loose ]
commonName              = supplied
countryName             = optional
stateOrProvinceName     = optional
localityName            = optional
organizationName        = optional
organizationalUnitName  = optional
emailAddress            = optional

[ client_cert ]
basicConstraints       = critical, CA:FALSE
keyUsage               = critical, digitalSignature
extendedKeyUsage       = clientAuth
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid,issuer
crlDistributionPoints  = URI:${CRL_URL}

[ crl_ext ]
authorityKeyIdentifier = keyid:always
EOF

    chmod 600 "$CA_CONFIG"
}

generate_crl() {
    log "Generating CRL..."

    openssl ca \
        -batch \
        -config "$CA_CONFIG" \
        -gencrl \
        -out "$CRL_FILE"

    openssl crl \
        -in "$CRL_FILE" \
        -noout \
        -verify \
        -CAfile "$CA_CERT"

    chmod 644 "$CRL_FILE"

    log "CRL generated and verified: $CRL_FILE"
}

validate_client_id() {
    local client_id="$1"

    [[ "$client_id" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] ||
        die "Invalid device ID. Use 1-64 letters, numbers, dots, underscores or hyphens."
}

issue_client_cert() {
    local client_id="$1"
    local device_dir="${CLIENT_DIR}/${client_id}"
    local key_file="${device_dir}/${client_id}.key"
    local csr_file="${device_dir}/${client_id}.csr"
    local cert_file="${device_dir}/${client_id}.crt"

    validate_client_id "$client_id"

    [[ ! -e "$device_dir" ]] ||
        die "Device already exists. Refusing to overwrite: $device_dir"

    mkdir -p "$device_dir"
    chmod 700 "$device_dir"

    log "Generating private key for ${client_id}..."

    openssl genpkey \
        -algorithm RSA \
        -pkeyopt rsa_keygen_bits:2048 \
        -out "$key_file"

    chmod 600 "$key_file"

    openssl req \
        -new \
        -key "$key_file" \
        -subj "/C=EG/O=GridGuard/OU=IoT-Devices/CN=${client_id}" \
        -out "$csr_file"

    log "Signing certificate for ${client_id}..."

    openssl ca \
        -batch \
        -config "$CA_CONFIG" \
        -extensions client_cert \
        -days "$CLIENT_CERT_DAYS" \
        -in "$csr_file" \
        -out "$cert_file"

    rm -f "$csr_file"
    chmod 644 "$cert_file"

    openssl verify \
        -purpose sslclient \
        -CAfile "$CA_CERT" \
        "$cert_file"

    log "Certificate issued successfully."

    openssl x509 \
        -in "$cert_file" \
        -noout \
        -subject \
        -serial \
        -fingerprint \
        -sha256

    generate_crl
}

revoke_client_cert() {
    local client_id="$1"
    local cert_file="${CLIENT_DIR}/${client_id}/${client_id}.crt"

    validate_client_id "$client_id"

    [[ -f "$cert_file" ]] ||
        die "Certificate not found: $cert_file"

    log "Revoking certificate for ${client_id}..."

    openssl ca \
        -batch \
        -config "$CA_CONFIG" \
        -revoke "$cert_file" \
        -crl_reason keyCompromise

    generate_crl

    log "Certificate revoked: ${client_id}"
}

usage() {
    cat <<EOF
GridGuard device certificate manager

Usage:
  $0 issue <device-id>
  $0 revoke <device-id>
  $0 crl

Examples:
  $0 issue esp32-transformer-01
  $0 issue iot-simulator-01
  $0 revoke esp32-transformer-01
  $0 crl
EOF
}

initialize_database
write_ca_config

case "${1:-}" in
    issue)
        [[ $# -eq 2 ]] || die "Usage: $0 issue <device-id>"
        issue_client_cert "$2"
        ;;
    revoke)
        [[ $# -eq 2 ]] || die "Usage: $0 revoke <device-id>"
        revoke_client_cert "$2"
        ;;
    crl)
        [[ $# -eq 1 ]] || die "Usage: $0 crl"
        generate_crl
        ;;
    *)
        usage
        exit 1
        ;;
esac