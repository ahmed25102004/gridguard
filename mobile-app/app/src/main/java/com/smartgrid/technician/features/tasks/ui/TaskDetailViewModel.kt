package com.smartgrid.technician.features.tasks.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.features.tasks.data.TaskRepository
import com.smartgrid.technician.features.tasks.domain.QueuedMutation
import com.smartgrid.technician.features.tasks.domain.WorkLog
import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class TaskDetailUiState(
    val workOrder: WorkOrder? = null,
    val workLogs: List<WorkLog> = emptyList(),
    val pendingMutations: List<QueuedMutation> = emptyList(),
    val pendingConfirmationStatus: WorkOrderStatus? = null,
    val isLoading: Boolean = false,
    val isOffline: Boolean = false,
    val errorMessage: String? = null,
    val statusMessage: String? = null,
    val isSavingWorkLog: Boolean = false,
    val workLogError: String? = null,
    val workLogSaved: Boolean = false
)

class TaskDetailViewModel(
    private val taskRepository: TaskRepository,
    private val connectivityObserver: ConnectivityObserver
) : ViewModel() {

    private val _uiState = MutableStateFlow(TaskDetailUiState())
    val uiState: StateFlow<TaskDetailUiState> = _uiState.asStateFlow()

    init {
        viewModelScope.launch {
            connectivityObserver.observe().collect { status ->
                _uiState.update {
                    it.copy(isOffline = status != ConnectivityObserver.Status.AVAILABLE)
                }
            }
        }
    }

    fun loadWorkOrder(workOrderId: String) {
        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    isLoading = true,
                    errorMessage = null,
                    statusMessage = null
                )
            }

            val orderResult = taskRepository.getWorkOrderById(workOrderId)
            val logsResult = taskRepository.getWorkLogsForOrder(workOrderId)
            val mutations = taskRepository.getPendingMutations(workOrderId)

            orderResult.fold(
                onSuccess = { order ->
                    _uiState.update {
                        it.copy(
                            workOrder = order,
                            workLogs = logsResult.getOrDefault(emptyList()),
                            pendingMutations = mutations,
                            isLoading = false,
                            errorMessage = null
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            errorMessage = error.message ?: "Work order could not be loaded."
                        )
                    }
                }
            )
        }
    }

    fun requestStatusTransition(targetStatus: WorkOrderStatus) {
        val current = _uiState.value.workOrder ?: return
        if (!current.status.canTransitionTo(targetStatus)) {
            _uiState.update {
                it.copy(
                    errorMessage = "Invalid transition: ${current.status.displayName} cannot move directly to ${targetStatus.displayName}."
                )
            }
            return
        }
        _uiState.update {
            it.copy(
                pendingConfirmationStatus = targetStatus,
                errorMessage = null
            )
        }
    }

    fun dismissStatusConfirmation() {
        _uiState.update { it.copy(pendingConfirmationStatus = null) }
    }

    fun confirmStatusTransition() {
        val order = _uiState.value.workOrder ?: return
        val target = _uiState.value.pendingConfirmationStatus ?: return

        _uiState.update { it.copy(pendingConfirmationStatus = null, isLoading = true) }

        viewModelScope.launch {
            val result = taskRepository.transitionWorkOrderStatus(order.id, target)
            val mutations = taskRepository.getPendingMutations(order.id)

            result.fold(
                onSuccess = { updatedOrder ->
                    _uiState.update {
                        it.copy(
                            workOrder = updatedOrder,
                            pendingMutations = mutations,
                            isLoading = false,
                            errorMessage = null,
                            statusMessage = "Status updated to ${updatedOrder.status.displayName} (queued offline with UUID key)."
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            errorMessage = error.message ?: "Status update failed."
                        )
                    }
                }
            )
        }
    }

    fun submitWorkLog(
        technicianId: String,
        laborHoursInput: String,
        repairActions: String,
        replacedComponents: String
    ) {
        val order = _uiState.value.workOrder ?: return
        val parsedHours = laborHoursInput.trim().toDoubleOrNull()
        if (parsedHours == null || parsedHours <= 0.0) {
            _uiState.update {
                it.copy(workLogError = "Please enter valid labor hours greater than 0.")
            }
            return
        }
        if (repairActions.isBlank()) {
            _uiState.update {
                it.copy(workLogError = "Repair actions taken are required.")
            }
            return
        }

        _uiState.update {
            it.copy(isSavingWorkLog = true, workLogError = null, workLogSaved = false)
        }

        viewModelScope.launch {
            val result = taskRepository.saveWorkLog(
                workOrderId = order.id,
                technicianId = technicianId,
                laborHours = parsedHours,
                repairActions = repairActions,
                replacedComponents = replacedComponents
            )
            val logs = taskRepository.getWorkLogsForOrder(order.id).getOrDefault(emptyList())
            val mutations = taskRepository.getPendingMutations(order.id)

            result.fold(
                onSuccess = {
                    _uiState.update {
                        it.copy(
                            workLogs = logs,
                            pendingMutations = mutations,
                            isSavingWorkLog = false,
                            workLogError = null,
                            workLogSaved = true
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isSavingWorkLog = false,
                            workLogError = error.message ?: "Failed to save work log.",
                            workLogSaved = false
                        )
                    }
                }
            )
        }
    }

    fun resetWorkLogFormState() {
        _uiState.update {
            it.copy(workLogError = null, workLogSaved = false)
        }
    }

    fun clearMessages() {
        _uiState.update { it.copy(errorMessage = null, statusMessage = null) }
    }
}
