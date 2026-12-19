package com.smartgrid.technician

import android.app.Application
import com.smartgrid.technician.core.di.AppContainer
import com.smartgrid.technician.core.di.DefaultAppContainer
import com.smartgrid.technician.features.alerts.data.BaselineAlerts
import com.smartgrid.technician.features.assets.data.BaselineAssets
import com.smartgrid.technician.features.assistant.data.BaselineManualExcerpts
import com.smartgrid.technician.features.tasks.data.BaselineWorkOrders
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * Base Application class for the Smart Grid Technician mobile app.
 */
class SmartGridApplication : Application() {

    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = DefaultAppContainer(this)

        // Initialize encrypted database and seed baseline caches safely in background
        CoroutineScope(Dispatchers.IO).launch {
            try {
                container.localDb
                container.assetRepository.seedInitialAssetsIfEmpty(BaselineAssets.initialList)
                container.taskRepository.seedInitialWorkOrdersIfEmpty(BaselineWorkOrders.initialList)
                container.assistantRepository.seedManualExcerptsIfEmpty(BaselineManualExcerpts.initialList)
                container.alertRepository.seedInitialAlertsIfEmpty(BaselineAlerts.initialList)
                container.syncService.refreshState()
                container.syncService.startMonitoring()
            } catch (_: Exception) {}
        }
    }
}
