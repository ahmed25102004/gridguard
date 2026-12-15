package com.smartgrid.technician.features.alerts.data

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow

/**
 * Clean abstraction for a remote anomaly alert feed/API.
 */
interface AlertService {
    fun isConfigured(): Boolean
    suspend fun fetchLatestAlerts(): Result<List<AlertEntity>>
    fun observeIncomingAlerts(): Flow<AlertEntity>
}

/**
 * Default configurable AlertService.
 * No live telemetry/alert backend endpoint is deployed in the repository yet,
 * so [isConfigured] returns false and local encrypted persistence serves alerts cleanly.
 */
class ConfigurableAlertService(
    @Volatile var endpointUrl: String? = null
) : AlertService {

    override fun isConfigured(): Boolean = !endpointUrl.isNullOrBlank()

    override suspend fun fetchLatestAlerts(): Result<List<AlertEntity>> {
        if (!isConfigured()) {
            return Result.success(emptyList())
        }
        return Result.success(emptyList())
    }

    override fun observeIncomingAlerts(): Flow<AlertEntity> = emptyFlow()
}
