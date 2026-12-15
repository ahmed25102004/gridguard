package com.smartgrid.technician.features.alerts.data

/**
 * Priority classification for grid telemetry anomaly alerts.
 */
enum class AlertPriority(val displayName: String, val sortOrder: Int) {
    EMERGENCY("Emergency", 0),
    ROUTINE("Routine", 1);

    companion object {
        fun fromKey(key: String?): AlertPriority {
            return entries.firstOrNull {
                it.name.equals(key, ignoreCase = true) ||
                    it.displayName.equals(key, ignoreCase = true)
            } ?: ROUTINE
        }
    }
}

/**
 * Lifecycle status of a detected grid anomaly alert.
 */
enum class AlertStatus(val displayName: String) {
    ACTIVE("Active"),
    ACKNOWLEDGED("Acknowledged"),
    WORK_ORDER_CREATED("Work Order Created"),
    RESOLVED("Resolved");

    companion object {
        fun fromKey(key: String?): AlertStatus {
            return entries.firstOrNull {
                it.name.equals(key, ignoreCase = true) ||
                    it.displayName.equals(key, ignoreCase = true)
            } ?: ACTIVE
        }
    }
}

/**
 * Encrypted local entity representing a grid anomaly alert.
 */
data class AlertEntity(
    val alertId: String,
    val assetId: String,
    val assetName: String,
    val substationLocation: String,
    val anomalyType: String,
    val shortDescription: String,
    val telemetryValue: String,
    val expectedThreshold: String?,
    val priority: AlertPriority,
    val detectedAt: Long,
    val aiRecommendation: String?,
    val status: AlertStatus = AlertStatus.ACTIVE,
    val notified: Boolean = false,
    val linkedWorkOrderId: String? = null,
    val manualSourceTitle: String? = null,
    val manualPageNumber: Int? = null
)
