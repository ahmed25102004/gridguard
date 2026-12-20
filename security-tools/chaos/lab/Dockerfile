# Chaos lab image: used for both the client (NET_ADMIN, chaos is injected here) and the collector.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends iproute2 iptables \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "paho-mqtt>=2.0,<3"

WORKDIR /app
COPY chaos_workload.py /app/chaos_workload.py