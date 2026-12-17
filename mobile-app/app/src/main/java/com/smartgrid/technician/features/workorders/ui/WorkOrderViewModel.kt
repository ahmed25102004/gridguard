package com.smartgrid.technician.features.workorders.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.smartgrid.technician.features.alerts.data.AlertEntity
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.workorders.data.WorkOrderRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class QuickWorkOrderUiState(
    val isVisible: Boolean = false,
    val originatingAlertId: String = "",
    val assetId: String = "",
    val assetName: String = "",
    val substationLocation: String = "",
    val title: String = "",
    val priority: WorkOrderPriority = WorkOrderPriority.EMERGENCY,
    val repairNotes: String = "",
    val existingLinkedWorkOrderId: String? = null,
    val isSubmitting: Boolean = false,
    val validationError: String? = null,
    val errorMessage: String? = null,
    val createdWorkOrderId: String? = null
)

class WorkOrderViewModel(
    private val workOrderRepository: WorkOrderRepository
) : ViewModel() {

    private val _uiState = MutableStateFlow(QuickWorkOrderUiState())
    val uiState: StateFlow<QuickWorkOrderUiState> = _uiState.asStateFlow()

    /**
     * Opens the Quick-Create Work Order dialog synchronously with pre-filled alert context.
     */
    fun openForAlert(alert: AlertEntity) {
        val prefilledNotes = buildString {
            append(alert.shortDescription)
            if (!alert.aiRecommendation.isNullOrBlank()) {
                append("\n\nAI Troubleshooting Recommendation:\n")
                append(alert.aiRecommendation)
            }
        }
        _uiState.value = QuickWorkOrderUiState(
            isVisible = true,
            originatingAlertId = alert.alertId,
            assetId = alert.assetId,
            assetName = alert.assetName,
            substationLocation = alert.substationLocation,
            title = "${alert.anomalyType} — ${alert.assetId}",
            priority = WorkOrderPriority.EMERGENCY,
            repairNotes = prefilledNotes,
            existingLinkedWorkOrderId = alert.linkedWorkOrderId
        )
    }

    fun onAssetIdChanged(value: String) {
        _uiState.update { it.copy(assetId = value, validationError = null, errorMessage = null) }
    }

    fun onTitleChanged(value: String) {
        _uiState.update { it.copy(title = value, validationError = null, errorMessage = null) }
    }

    fun onLocationChanged(value: String) {
        _uiState.update { it.copy(substationLocation = value, validationError = null, errorMessage = null) }
    }

    fun onRepairNotesChanged(value: String) {
        _uiState.update { it.copy(repairNotes = value, validationError = null, errorMessage = null) }
    }

    fun onPriorityChanged(priority: WorkOrderPriority) {
        _uiState.update { it.copy(priority = priority) }
    }

    fun submit(technicianId: String) {
        val state = _uiState.value
        if (state.isSubmitting) return

        if (state.existingLinkedWorkOrderId != null) {
            _uiState.update {
                it.copy(
                    errorMessage = "Work Order ${state.existingLinkedWorkOrderId} is already linked to this alert."
                )
            }
            return
        }

        if (state.assetId.isBlank()) {
            _uiState.update { it.copy(validationError = "Asset identifier is required.") }
            return
        }
        if (state.title.isBlank()) {
            _uiState.update { it.copy(validationError = "Work order title is required.") }
            return
        }
        if (state.repairNotes.isBlank()) {
            _uiState.update { it.copy(validationError = "Recommended repair notes are required.") }
            return
        }

        _uiState.update {
            it.copy(isSubmitting = true, validationError = null, errorMessage = null)
        }

        viewModelScope.launch {
            val result = workOrderRepository.createWorkOrderFromAlert(
                alertId = state.originatingAlertId,
                assetId = state.assetId,
                assetName = state.assetName,
                substationLocation = state.substationLocation,
                title = state.title,
                repairNotes = state.repairNotes,
                priority = state.priority,
                technicianId = technicianId
            )
            result.fold(
                onSuccess = { created ->
                    _uiState.update {
                        it.copy(
                            isSubmitting = false,
                            createdWorkOrderId = created.id,
                            existingLinkedWorkOrderId = created.id
                        )
                    }
                },
                onFailure = { err ->
                    _uiState.update {
                        it.copy(
                            isSubmitting = false,
                            errorMessage = err.message ?: "Failed to create Work Order."
                        )
                    }
                }
            )
        }
    }

    fun dismiss() {
        _uiState.value = QuickWorkOrderUiState(isVisible = false)
    }
}
