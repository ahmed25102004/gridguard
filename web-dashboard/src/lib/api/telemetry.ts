import { apiFetch, getAccessToken } from "./client";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface TelemetryReading {
  id: number;
  asset_code: string;
  asset_pk?: number | null;
  substation_id?: number | null;
  asset_type?: string | null;
  region?: string | null;
  city?: string | null;
  voltage_rms?: number | null;
  current_a?: number | null;
  power_w?: number | null;
  temperature_c?: number | null;
  load_percent?: number | null;
  frequency_hz?: number | null;
  power_factor?: number | null;
  health_score?: number | null;
  failure_probability?: number | null;
  synthetic_fault?: string | null;
  source: string;
  topic?: string | null;
  recorded_at: string;
  created_at: string;
}

export interface TelemetryAlert {
  id: number;
  asset_code: string;
  asset_pk?: number | null;
  substation_id?: number | null;
  reading_id?: number | null;
  rule_code: string;
  severity: "CRITICAL" | "WARNING" | "INFO" | string;
  title: string;
  message: string;
  metric_name?: string | null;
  metric_value?: number | null;
  acknowledged: boolean;
  acknowledged_by_id?: number | null;
  acknowledged_at?: string | null;
  work_order_id?: number | null;
  triggered_at: string;
  updated_at: string;
}

export interface TelemetryIngestResult {
  ingested_count: number;
  alerts_triggered: number;
  readings: TelemetryReading[];
  alerts: TelemetryAlert[];
}

export interface TelemetryStatus {
  mqtt_enabled: boolean;
  mqtt_connected: boolean;
  mqtt_broker: string;
  mqtt_topic: string;
  total_readings: number;
  active_alerts: number;
  critical_alerts: number;
  last_reading_at?: string | null;
}

export async function fetchTelemetryStatus(
  substationId?: number
): Promise<TelemetryStatus> {
  const qs = substationId ? `?substation_id=${substationId}` : "";
  return apiFetch<TelemetryStatus>(`/telemetry/status${qs}`);
}

export async function fetchLatestTelemetry(params?: {
  substation_id?: number;
  asset_code?: string;
  limit?: number;
}): Promise<TelemetryReading[]> {
  const q = new URLSearchParams();
  if (params?.substation_id) q.set("substation_id", String(params.substation_id));
  if (params?.asset_code) q.set("asset_code", params.asset_code);
  if (params?.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<TelemetryReading[]>(`/telemetry/latest${qs ? `?${qs}` : ""}`);
}

export async function fetchTelemetryHistory(params?: {
  asset_code?: string;
  substation_id?: number;
  limit?: number;
}): Promise<TelemetryReading[]> {
  const q = new URLSearchParams();
  if (params?.asset_code) q.set("asset_code", params.asset_code);
  if (params?.substation_id) q.set("substation_id", String(params.substation_id));
  if (params?.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<TelemetryReading[]>(`/telemetry/history${qs ? `?${qs}` : ""}`);
}

export async function ingestTelemetryJson(
  payload: unknown
): Promise<TelemetryIngestResult> {
  return apiFetch<TelemetryIngestResult>("/telemetry/ingest", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function uploadTelemetryJsonFile(
  file: File
): Promise<TelemetryIngestResult> {
  const token = getAccessToken();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${API_BASE_URL}/telemetry/ingest/file`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });

  if (!res.ok) {
    let detail = `Failed to upload JSON telemetry (HTTP ${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  return (await res.json()) as TelemetryIngestResult;
}

export async function fetchTelemetryAlerts(params?: {
  substation_id?: number;
  severity?: string;
  include_acknowledged?: boolean;
  limit?: number;
}): Promise<TelemetryAlert[]> {
  const q = new URLSearchParams();
  if (params?.substation_id) q.set("substation_id", String(params.substation_id));
  if (params?.severity && params.severity !== "ALL") q.set("severity", params.severity);
  if (params?.include_acknowledged) q.set("include_acknowledged", "true");
  if (params?.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<TelemetryAlert[]>(`/telemetry/alerts${qs ? `?${qs}` : ""}`);
}

export async function acknowledgeTelemetryAlert(
  alertId: number,
  workOrderId?: number
): Promise<TelemetryAlert> {
  return apiFetch<TelemetryAlert>(`/telemetry/alerts/${alertId}/acknowledge`, {
    method: "POST",
    body: JSON.stringify(workOrderId ? { work_order_id: workOrderId } : {}),
  });
}

export interface TelemetrySseEvent {
  type: "connected" | "telemetry";
  reading?: TelemetryReading;
  alerts?: TelemetryAlert[];
}

export interface LiveAlertPayload {
  event_type: "ALERT_TRIGGERED" | "ALERT_ACKNOWLEDGED" | string;
  event_id: string;
  alert_uid?: string | null;
  alert_id?: number | null;
  asset_id: string;
  asset_type?: string | null;
  substation_id?: number | null;
  reading_id?: number | null;
  rule_code: string;
  severity: "CRITICAL" | "WARNING" | "INFO" | string;
  status: "ACTIVE" | "ACKNOWLEDGED" | "RESOLVED" | string;
  acknowledged?: boolean;
  acknowledged_at?: string | null;
  metric_name: string;
  metric_value: number;
  threshold: number;
  unit: string;
  title: string;
  message: string;
  dedup_key: string;
  cooldown_seconds: number;
  triggered_at: string;
}

export async function fetchLiveAlerts(params?: {
  substation_id?: number;
  severity?: string;
  include_acknowledged?: boolean;
  limit?: number;
}): Promise<LiveAlertPayload[]> {
  const q = new URLSearchParams();
  if (params?.substation_id) q.set("substation_id", String(params.substation_id));
  if (params?.severity && params.severity !== "ALL") q.set("severity", params.severity);
  if (params?.include_acknowledged) q.set("include_acknowledged", "true");
  if (params?.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<LiveAlertPayload[]>(`/alerts/live${qs ? `?${qs}` : ""}`);
}

export async function acknowledgeLiveAlert(
  alertRef: string | number
): Promise<LiveAlertPayload> {
  return apiFetch<LiveAlertPayload>(
    `/alerts/live/${encodeURIComponent(String(alertRef))}/acknowledge`,
    {
      method: "POST",
    }
  );
}

function buildAlertsWebSocketUrl(token: string): string {
  const wsBase = API_BASE_URL.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:");
  return `${wsBase}/ws/alerts?token=${encodeURIComponent(token)}`;
}

export function subscribeAlertWebSocket(
  onAlert: (alert: LiveAlertPayload) => void,
  onStatusChange?: (connected: boolean) => void
): () => void {
  if (typeof window === "undefined" || typeof WebSocket === "undefined") {
    return () => {};
  }

  let closedByCaller = false;
  let socket: WebSocket | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let pingTimer: ReturnType<typeof setInterval> | null = null;
  let attempt = 0;

  const clearTimers = () => {
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (pingTimer !== null) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
  };

  const connect = () => {
    if (closedByCaller) return;
    const token = getAccessToken();
    if (!token) {
      onStatusChange?.(false);
      return;
    }

    try {
      socket = new WebSocket(buildAlertsWebSocketUrl(token));
    } catch {
      onStatusChange?.(false);
      return;
    }

    socket.onopen = () => {
      attempt = 0;
      onStatusChange?.(true);
      if (pingTimer !== null) clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (socket && socket.readyState === WebSocket.OPEN) {
          try {
            socket.send("ping");
          } catch {
            // ignore keepalive send errors
          }
        }
      }, 25000);
    };

    socket.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(String(ev.data)) as Record<string, unknown>;
        if (parsed.type === "connection_ack" || parsed.type === "pong") {
          return;
        }
        if (typeof parsed.asset_id === "string" && typeof parsed.rule_code === "string") {
          onAlert(parsed as unknown as LiveAlertPayload);
        }
      } catch {
        // ignore malformed WebSocket frames
      }
    };

    socket.onclose = () => {
      onStatusChange?.(false);
      if (pingTimer !== null) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
      if (!closedByCaller) {
        const delayMs = Math.min(15000, 1000 * Math.pow(2, attempt));
        attempt += 1;
        reconnectTimer = setTimeout(connect, delayMs);
      }
    };

    socket.onerror = () => {
      onStatusChange?.(false);
    };
  };

  connect();

  return () => {
    closedByCaller = true;
    clearTimers();
    if (socket) {
      try {
        socket.close();
      } catch {
        // ignore close error
      }
      socket = null;
    }
    onStatusChange?.(false);
  };
}

export function subscribeTelemetryStream(
  onMessage: (event: TelemetrySseEvent) => void,
  onStatusChange?: (connected: boolean) => void
): () => void {
  if (typeof window === "undefined" || typeof EventSource === "undefined") {
    return () => {};
  }
  const token = getAccessToken();
  if (!token) return () => {};

  const source = new EventSource(
    `${API_BASE_URL}/telemetry/stream?token=${encodeURIComponent(token)}`
  );

  source.onopen = () => {
    onStatusChange?.(true);
  };

  source.onmessage = (ev) => {
    try {
      const parsed = JSON.parse(ev.data) as TelemetrySseEvent;
      if (parsed.type === "connected") {
        onStatusChange?.(true);
      } else {
        onMessage(parsed);
      }
    } catch {
      // ignore malformed SSE chunk
    }
  };

  source.onerror = () => {
    onStatusChange?.(false);
  };

  return () => {
    source.close();
    onStatusChange?.(false);
  };
}
