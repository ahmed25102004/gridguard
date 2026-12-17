"""GridGuard AI - THE SYNERGY BRIDGE package connecting anomaly alerts to RAG citations."""

from .synergy_bridge import (
    ANOMALY_QUERY_PROFILES,
    SYNERGY_DIAGNOSTIC_PROMPT_TEMPLATE,
    SynergyAuditRecord,
    SynergyBridge,
    SynergyBridgeResult,
    SynergyCitation,
    build_diagnostic_prompt,
    get_synergy_bridge,
)

__all__ = [
    "ANOMALY_QUERY_PROFILES",
    "SYNERGY_DIAGNOSTIC_PROMPT_TEMPLATE",
    "SynergyAuditRecord",
    "SynergyBridge",
    "SynergyBridgeResult",
    "SynergyCitation",
    "build_diagnostic_prompt",
    "get_synergy_bridge",
]
