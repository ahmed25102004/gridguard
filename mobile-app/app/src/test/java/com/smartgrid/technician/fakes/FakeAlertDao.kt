package com.smartgrid.technician.fakes

import com.smartgrid.technician.features.alerts.data.AlertDao
import com.smartgrid.technician.features.alerts.data.AlertEntity
import com.smartgrid.technician.features.alerts.data.AlertStatus

/**
 * In-memory test double for AlertDao supporting duplicate suppression,
 * notification state tracking, and Work Order linking.
 */
class FakeAlertDao : AlertDao {

    private val alerts = linkedMapOf<String, AlertEntity>()

    override fun insertAlertIfAbsent(alert: AlertEntity): Boolean {
        if (alerts.containsKey(alert.alertId)) return false
        alerts[alert.alertId] = alert
        return true
    }

    override fun upsertAlerts(alerts: List<AlertEntity>): Int {
        var count = 0
        for (a in alerts) {
            if (!this.alerts.containsKey(a.alertId)) {
                this.alerts[a.alertId] = a
                count++
            }
        }
        return count
    }

    override fun getAllAlerts(): List<AlertEntity> {
        return alerts.values.sortedWith(compareBy({ it.priority.sortOrder }, { -it.detectedAt }))
    }

    override fun getAlertById(alertId: String): AlertEntity? = alerts[alertId]

    override fun getAlertCount(): Int = alerts.size

    override fun markAlertNotified(alertId: String): Boolean {
        val existing = alerts[alertId] ?: return false
        alerts[alertId] = existing.copy(notified = true)
        return true
    }

    override fun updateAlertStatus(alertId: String, status: AlertStatus): Boolean {
        val existing = alerts[alertId] ?: return false
        alerts[alertId] = existing.copy(status = status)
        return true
    }

    override fun linkWorkOrder(alertId: String, workOrderId: String): Boolean {
        val existing = alerts[alertId] ?: return false
        alerts[alertId] = existing.copy(
            linkedWorkOrderId = workOrderId,
            status = AlertStatus.WORK_ORDER_CREATED
        )
        return true
    }
}
