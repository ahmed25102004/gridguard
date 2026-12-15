package com.smartgrid.technician.features.alerts.data

import com.smartgrid.technician.core.database.ChatHistoryDao
import com.smartgrid.technician.features.assistant.domain.ManualExcerpt
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext

/**
 * Repository managing grid anomaly alerts, encrypted SQLCipher persistence,
 * duplicate prevention, Work Order linking, and offline cached manual lookup.
 */
interface AlertRepository {
    val alertsFlow: StateFlow<List<AlertEntity>>

    suspend fun seedInitialAlertsIfEmpty(baseline: List<AlertEntity>)
    suspend fun loadAlerts(): Result<List<AlertEntity>>
    suspend fun getAlertById(alertId: String): AlertEntity?
    suspend fun ingestAlert(alert: AlertEntity): Boolean
    suspend fun markAlertNotified(alertId: String): Boolean
    suspend fun updateAlertStatus(alertId: String, status: AlertStatus): Boolean
    suspend fun linkWorkOrderToAlert(alertId: String, workOrderId: String): Boolean
    suspend fun getCachedManualForAlert(alert: AlertEntity): ManualExcerpt?
}

class AlertRepositoryImpl(
    private val alertDao: AlertDao,
    private val chatHistoryDao: ChatHistoryDao,
    private val alertService: AlertService,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO
) : AlertRepository {

    private val _alertsFlow = MutableStateFlow<List<AlertEntity>>(emptyList())
    override val alertsFlow: StateFlow<List<AlertEntity>> = _alertsFlow.asStateFlow()

    override suspend fun seedInitialAlertsIfEmpty(baseline: List<AlertEntity>) =
        withContext(ioDispatcher) {
            if (alertDao.getAlertCount() == 0) {
                alertDao.upsertAlerts(baseline)
            }
            _alertsFlow.value = alertDao.getAllAlerts()
        }

    override suspend fun loadAlerts(): Result<List<AlertEntity>> = withContext(ioDispatcher) {
        try {
            if (alertService.isConfigured()) {
                alertService.fetchLatestAlerts().onSuccess { remoteAlerts ->
                    if (remoteAlerts.isNotEmpty()) {
                        alertDao.upsertAlerts(remoteAlerts)
                    }
                }
            }
            val localAlerts = alertDao.getAllAlerts()
            _alertsFlow.value = localAlerts
            Result.success(localAlerts)
        } catch (e: Exception) {
            val fallback = try {
                alertDao.getAllAlerts()
            } catch (_: Exception) {
                emptyList()
            }
            _alertsFlow.value = fallback
            Result.failure(e)
        }
    }

    override suspend fun getAlertById(alertId: String): AlertEntity? = withContext(ioDispatcher) {
        alertDao.getAlertById(alertId)
    }

    override suspend fun ingestAlert(alert: AlertEntity): Boolean = withContext(ioDispatcher) {
        val inserted = alertDao.insertAlertIfAbsent(alert)
        if (inserted) {
            _alertsFlow.value = alertDao.getAllAlerts()
        }
        inserted
    }

    override suspend fun markAlertNotified(alertId: String): Boolean = withContext(ioDispatcher) {
        val updated = alertDao.markAlertNotified(alertId)
        if (updated) {
            _alertsFlow.value = alertDao.getAllAlerts()
        }
        updated
    }

    override suspend fun updateAlertStatus(alertId: String, status: AlertStatus): Boolean =
        withContext(ioDispatcher) {
            val updated = alertDao.updateAlertStatus(alertId, status)
            if (updated) {
                _alertsFlow.value = alertDao.getAllAlerts()
            }
            updated
        }

    override suspend fun linkWorkOrderToAlert(alertId: String, workOrderId: String): Boolean =
        withContext(ioDispatcher) {
            val updated = alertDao.linkWorkOrder(alertId, workOrderId)
            if (updated) {
                _alertsFlow.value = alertDao.getAllAlerts()
            }
            updated
        }

    override suspend fun getCachedManualForAlert(alert: AlertEntity): ManualExcerpt? =
        withContext(ioDispatcher) {
            val title = alert.manualSourceTitle
            val page = alert.manualPageNumber
            if (!title.isNullOrBlank() && page != null) {
                return@withContext chatHistoryDao.getManualExcerpt(title, page)
            }
            chatHistoryDao.searchManualExcerpts(alert.anomalyType).firstOrNull()
        }
}
