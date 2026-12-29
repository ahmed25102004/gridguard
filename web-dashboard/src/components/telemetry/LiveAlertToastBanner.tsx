"use client";

import React from "react";
import {
  AlertTriangle,
  Check,
  Clock,
  ShieldAlert,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import { LiveAlertPayload } from "../../lib/api/telemetry";
import { getLiveAlertKey } from "../layout/DashboardContext";

interface LiveAlertCardProps {
  alert: LiveAlertPayload;
  canOperate: boolean;
  variant: "toast" | "compact" | "panel";
  onAcknowledge: (alert: LiveAlertPayload) => void;
  onCreateWorkOrder: (assetId: string) => void;
  onAskAssistant: (alert: LiveAlertPayload) => void;
  onDismiss?: (key: string) => void;
}

export function LiveAlertCard({
  alert,
  canOperate,
  variant,
  onAcknowledge,
  onCreateWorkOrder,
  onAskAssistant,
  onDismiss,
}: LiveAlertCardProps) {
  const key = getLiveAlertKey(alert);
  const isCritical = alert.severity === "CRITICAL";
  const isDriftWarning =
    alert.rule_code.startsWith("DATA_DRIFT_") ||
    alert.rule_code === "CONCEPT_DRIFT";
  const unitLabel = alert.unit ? ` ${alert.unit}` : "";

  const containerClasses =
    variant === "toast"
      ? `p-4 rounded-2xl border shadow-2xl backdrop-blur-md transition-all ${
          isCritical
            ? "bg-white border-[#EF4444] ring-2 ring-[#EF4444]/25"
            : "bg-white border-[#F59E0B] ring-1 ring-[#F59E0B]/20"
        }`
      : variant === "panel"
        ? `p-5 rounded-2xl border bg-white transition-colors ${
            isCritical
              ? "border-[#FCA5A5] bg-[#FEF2F2]/40"
              : "border-[#FCD34D] bg-[#FFFBEB]/40"
          }`
        : `p-3 rounded-xl border transition-colors ${
            isCritical
              ? "bg-[#FEF2F2]/60 border-[#FCA5A5]"
              : "bg-[#FFFBEB]/60 border-[#FCD34D]"
          }`;

  const testId =
    variant === "toast"
      ? `live-toast-${key}`
      : variant === "panel"
        ? `panel-alert-${key}`
        : `bell-alert-${key}`;

  return (
    <div
      className={containerClasses}
      data-testid={testId}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-1.5 flex-wrap">
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-extrabold uppercase ${
              isDriftWarning
                ? "bg-[#EDE9FE] text-[#6D28D9]"
                : isCritical
                  ? "bg-[#FEE2E2] text-[#B91C1C]"
                  : "bg-[#FEF3C7] text-[#B45309]"
            }`}
          >
            {isCritical ? (
              <ShieldAlert className="w-3 h-3" />
            ) : (
              <AlertTriangle className="w-3 h-3" />
            )}
            <span>{isDriftWarning ? "DRIFT WARNING" : alert.severity}</span>
          </span>
          <span className="text-[11px] font-mono font-extrabold text-[#123D78] bg-[#E8F1FB] px-2 py-0.5 rounded-md">
            {alert.asset_id}
          </span>
          <span className="text-[10px] font-mono font-bold text-[#B91C1C] bg-[#FEF2F2] border border-[#FECACA] px-1.5 py-0.5 rounded-md">
            {alert.metric_value}
            {unitLabel} / limit {alert.threshold}
            {unitLabel}
          </span>
        </div>

        {variant === "toast" && onDismiss && (
          <button
            type="button"
            onClick={() => onDismiss(key)}
            aria-label="Dismiss notification"
            data-testid={`dismiss-toast-${key}`}
            className="p-1 rounded-lg text-[#526174] hover:text-[#14243A] hover:bg-[#F3F6FA] transition cursor-pointer shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      <div className="mt-1.5 space-y-0.5">
        <p className="text-xs font-extrabold text-[#14243A] leading-snug">
          {alert.title}
        </p>
        <p className="text-[11px] text-[#526174] leading-snug">{alert.message}</p>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-1.5">
        <span className="text-[10px] font-mono text-[#526174] inline-flex items-center gap-1">
          <Clock className="w-3 h-3" />
          {new Date(alert.triggered_at).toLocaleTimeString()}
        </span>

        <div className="flex flex-wrap items-center gap-1.5">
          {canOperate && !alert.acknowledged && (
            <>
              <button
                type="button"
                onClick={() => onAcknowledge(alert)}
                data-testid={`ack-alert-${key}`}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-[#DCE3EC] bg-white hover:border-[#15803D] hover:text-[#15803D] text-[10px] font-bold text-[#14243A] transition cursor-pointer"
              >
                <Check className="w-3 h-3" />
                <span>Acknowledge</span>
              </button>
              <button
                type="button"
                onClick={() => onCreateWorkOrder(alert.asset_id)}
                data-testid={`wo-alert-${key}`}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#1769C2] hover:bg-[#123D78] text-white text-[10px] font-bold transition cursor-pointer"
              >
                <Wrench className="w-3 h-3" />
                <span>Create Work Order</span>
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => onAskAssistant(alert)}
            data-testid={`ask-alert-${key}`}
            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#0E1015] hover:bg-[#1B1F2A] text-white text-[10px] font-bold transition cursor-pointer"
          >
            <Sparkles className="w-3 h-3 text-[#93C5FD]" />
            <span>Ask AI Assistant</span>
          </button>
        </div>
      </div>
    </div>
  );
}

interface LiveAlertToastStackProps {
  alerts: LiveAlertPayload[];
  canOperate: boolean;
  onAcknowledge: (alert: LiveAlertPayload) => void;
  onCreateWorkOrder: (assetId: string) => void;
  onAskAssistant: (alert: LiveAlertPayload) => void;
  onDismiss: (key: string) => void;
}

export function LiveAlertToastStack({
  alerts,
  canOperate,
  onAcknowledge,
  onCreateWorkOrder,
  onAskAssistant,
  onDismiss,
}: LiveAlertToastStackProps) {
  if (alerts.length === 0) return null;

  return (
    <div
      data-testid="live-alert-toast-stack"
      aria-live="assertive"
      className="fixed top-20 right-4 z-40 w-[390px] max-w-[calc(100vw-2rem)] space-y-2.5"
    >
      {alerts.map((alert) => (
        <LiveAlertCard
          key={getLiveAlertKey(alert)}
          alert={alert}
          canOperate={canOperate}
          variant="toast"
          onAcknowledge={onAcknowledge}
          onCreateWorkOrder={onCreateWorkOrder}
          onAskAssistant={onAskAssistant}
          onDismiss={onDismiss}
        />
      ))}
    </div>
  );
}
