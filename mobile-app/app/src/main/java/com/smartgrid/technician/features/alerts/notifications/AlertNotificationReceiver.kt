package com.smartgrid.technician.features.alerts.notifications

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.smartgrid.technician.SmartGridApplication
import com.smartgrid.technician.features.alerts.data.AlertEntity
import com.smartgrid.technician.features.alerts.data.AlertPriority
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * BroadcastReceiver for local telemetry threshold breaches and alert events.
 * Persists incoming alerts into encrypted SQLCipher storage and dispatches
 * deduplicated notifications via [LocalNotificationManager].
 */
class AlertNotificationReceiver : BroadcastReceiver() {

    companion object {
        const val ACTION_ANOMALY_DETECTED = "com.smartgrid.technician.ACTION_ANOMALY_DETECTED"
        const val EXTRA_ALERT_ID = "alert_id"
        const val EXTRA_ASSET_ID = "asset_id"
        const val EXTRA_ASSET_NAME = "asset_name"
        const val EXTRA_LOCATION = "substation_location"
        const val EXTRA_ANOMALY_TYPE = "anomaly_type"
        const val EXTRA_DESCRIPTION = "short_description"
        const val EXTRA_TELEMETRY_VALUE = "telemetry_value"
        const val EXTRA_THRESHOLD = "expected_threshold"
        const val EXTRA_PRIORITY = "priority"
        const val EXTRA_AI_REC = "ai_recommendation"
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION_ANOMALY_DETECTED) return
        val alertId = intent.getStringExtra(EXTRA_ALERT_ID)?.takeIf { it.isNotBlank() } ?: return

        val alert = AlertEntity(
            alertId = alertId,
            assetId = intent.getStringExtra(EXTRA_ASSET_ID) ?: "UNKNOWN-ASSET",
            assetName = intent.getStringExtra(EXTRA_ASSET_NAME) ?: "Substation Asset",
            substationLocation = intent.getStringExtra(EXTRA_LOCATION) ?: "Assigned Substation",
            anomalyType = intent.getStringExtra(EXTRA_ANOMALY_TYPE) ?: "Telemetry Anomaly",
            shortDescription = intent.getStringExtra(EXTRA_DESCRIPTION) ?: "Telemetry threshold breached.",
            telemetryValue = intent.getStringExtra(EXTRA_TELEMETRY_VALUE) ?: "N/A",
            expectedThreshold = intent.getStringExtra(EXTRA_THRESHOLD),
            priority = AlertPriority.fromKey(intent.getStringExtra(EXTRA_PRIORITY)),
            detectedAt = System.currentTimeMillis(),
            aiRecommendation = intent.getStringExtra(EXTRA_AI_REC)
        )

        val app = context.applicationContext as? SmartGridApplication ?: return
        val pendingResult = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                val inserted = app.container.alertRepository.ingestAlert(alert)
                if (inserted) {
                    val posted = app.container.localNotificationManager.notifyAlert(alert)
                    if (posted) {
                        app.container.alertRepository.markAlertNotified(alert.alertId)
                    }
                }
            } finally {
                pendingResult.finish()
            }
        }
    }
}
