package com.smartgrid.technician.features.alerts.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.features.alerts.data.AlertEntity
import com.smartgrid.technician.features.alerts.data.AlertPriority
import com.smartgrid.technician.features.alerts.data.AlertRepository
import com.smartgrid.technician.features.alerts.data.AlertStatus
import com.smartgrid.technician.features.assistant.domain.ManualExcerpt
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class AlertUiState(
    val alerts: List<AlertEntity> = emptyList(),
    val selectedAlert: AlertEntity? = null,
    val cachedManualExcerpt: ManualExcerpt? = null,
    val isLoading: Boolean = false,
    val isOffline: Boolean = false,
    val errorMessage: String? = null
) {
    /**
     * Highest-priority active alert displayed in the home screen banner.
     */
    val primaryBannerAlert: AlertEntity?
        get() = alerts
            .filter { it.status != AlertStatus.RESOLVED }
            .sortedWith(compareBy({ it.priority.sortOrder }, { -it.detectedAt }))
            .firstOrNull()
}

class AlertViewModel(
    private val alertRepository: AlertRepository,
    private val connectivityObserver: ConnectivityObserver
) : ViewModel() {

    private val _uiState = MutableStateFlow(AlertUiState())
    val uiState: StateFlow<AlertUiState> = _uiState.asStateFlow()

    init {
        viewModelScope.launch {
            connectivityObserver.observe().collect { status ->
                _uiState.update {
                    it.copy(isOffline = status != ConnectivityObserver.Status.AVAILABLE)
                }
            }
        }

        viewModelScope.launch {
            alertRepository.alertsFlow.collect { latestAlerts ->
                _uiState.update { state ->
                    val refreshedSelected = state.selectedAlert?.let { sel ->
                        latestAlerts.firstOrNull { it.alertId == sel.alertId } ?: sel
                    }
                    state.copy(
                        alerts = latestAlerts,
                        selectedAlert = refreshedSelected
                    )
                }
            }
        }

        refreshAlerts()
    }

    fun refreshAlerts() {
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null) }
            val result = alertRepository.loadAlerts()
            result.fold(
                onSuccess = { loaded ->
                    _uiState.update {
                        it.copy(
                            alerts = loaded,
                            isLoading = false,
                            errorMessage = null
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            errorMessage = error.message ?: "Unable to refresh grid alerts."
                        )
                    }
                }
            )
        }
    }

    fun openAlertDetails(alertId: String) {
        viewModelScope.launch {
            val alert = alertRepository.getAlertById(alertId)
                ?: _uiState.value.alerts.firstOrNull { it.alertId == alertId }
                ?: return@launch
            val excerpt = alertRepository.getCachedManualForAlert(alert)
            _uiState.update {
                it.copy(
                    selectedAlert = alert,
                    cachedManualExcerpt = excerpt
                )
            }
        }
    }

    fun openAlertDetails(alert: AlertEntity) {
        viewModelScope.launch {
            val excerpt = alertRepository.getCachedManualForAlert(alert)
            _uiState.update {
                it.copy(
                    selectedAlert = alert,
                    cachedManualExcerpt = excerpt
                )
            }
        }
    }

    fun closeAlertDetails() {
        _uiState.update {
            it.copy(selectedAlert = null, cachedManualExcerpt = null)
        }
    }

    fun acknowledgeAlert(alertId: String) {
        viewModelScope.launch {
            alertRepository.updateAlertStatus(alertId, AlertStatus.ACKNOWLEDGED)
        }
    }
}
