# GridGuard - Sprint 5 / Lane 7: Scenario 3 IoT audit toolbox (attack scripts + tshark).
# Runs only on the isolated internal audit network. Root is intentional: tshark/dumpcap
# needs NET_RAW inside this throw-away container, which never touches a real network.
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends tshark nmap \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /audit
CMD ["sleep", "infinity"]