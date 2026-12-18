# GridGuard — Hostinger VPS + Docker Production Deployment Guide

**Domain:** `gridpulseintelligence.tech`  
**API Endpoint:** `https://api.gridpulseintelligence.tech`  
**Reverse Proxy / SSL:** Caddy v2 (automatic Let's Encrypt HTTPS + WSS)

---

## Step 1: Configure DNS on Hostinger hPanel

Open **Domains → `gridpulseintelligence.tech` → DNS / Nameservers** and add three `A` records pointing to your Hostinger VPS Public IPv4 address (`<VPS_IP>`):

| Type | Name | Points to | TTL |
| :--- | :--- | :--- | :--- |
| `A` | `@` | `<VPS_IP>` | `300` |
| `A` | `www` | `<VPS_IP>` | `300` |
| `A` | `api` | `<VPS_IP>` | `300` |

> Remove any conflicting default `A` or `AAAA` records for `@`, `www`, or `api` so Let's Encrypt HTTP-01 verification succeeds immediately.

---

## Step 2: Open Firewall Ports on Hostinger VPS

Allow SSH (`22`), HTTP (`80`), and HTTPS (`443`) only — keep `5432`, `6379`, `8000`, `8001`, and `3000` closed publicly:

```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
```

---

## Step 3: Clone & Configure Environment on VPS

```bash
git clone https://github.com/ahmed25102004/gridguard.git
cd gridguard

cp .env.prod.example .env
# Generate a strong JWT secret and edit passwords + GEMINI_API_KEY:
openssl rand -hex 32
nano .env
```

---

## Step 4: Build & Launch All Services

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

Check container status and Caddy TLS issuance:

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f caddy
```

---

## Step 5: Verify Production Health

```bash
curl -I https://gridpulseintelligence.tech
curl https://api.gridpulseintelligence.tech/health
```

- Dashboard: `https://gridpulseintelligence.tech`
- Core API Docs: `https://api.gridpulseintelligence.tech/docs`
- WebSockets: `wss://api.gridpulseintelligence.tech/ws/alerts`

---

## Updating Production Later

```bash
git pull origin main
docker compose -f docker-compose.prod.yml up -d --build
```
