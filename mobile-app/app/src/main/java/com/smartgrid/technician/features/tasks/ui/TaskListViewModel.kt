package com.smartgrid.technician.features.tasks.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.features.tasks.data.TaskRepository
import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class TaskListUiState(
    val workOrders: List<WorkOrder> = emptyList(),
    val selectedPriority: WorkOrderPriority? = null,
    val isLoading: Boolean = false,
    val isOffline: Boolean = false,
    val errorMessage: String? = null
) {
    val groupedByPriority: Map<WorkOrderPriority, List<WorkOrder>>
        get() {
            val filtered = if (selectedPriority == null) {
                workOrders
            } else {
                workOrders.filter { it.priority == selectedPriority }
            }
            return WorkOrderPriority.entries.mapNotNull { priority ->
                val items = filtered.filter { it.priority == priority }
                if (items.isNotEmpty()) priority to items else null
            }.toMap()
        }
}

class TaskListViewModel(
    private val taskRepository: TaskRepository,
    private val connectivityObserver: ConnectivityObserver
) : ViewModel() {

    private val _uiState = MutableStateFlow(TaskListUiState())
    val uiState: StateFlow<TaskListUiState> = _uiState.asStateFlow()

    init {
        viewModelScope.launch {
            connectivityObserver.observe().collect { status ->
                _uiState.update {
                    it.copy(isOffline = status != ConnectivityObserver.Status.AVAILABLE)
                }
            }
        }
        loadTasks()
    }

    fun loadTasks() {
        viewModelScope.launch {
            _uiState.update { it.copy(isLoading = true, errorMessage = null) }
            val result = taskRepository.getAssignedWorkOrders()
            result.fold(
                onSuccess = { orders ->
                    _uiState.update {
                        it.copy(
                            workOrders = orders,
                            isLoading = false,
                            errorMessage = null
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoading = false,
                            errorMessage = error.message ?: "Unable to load assigned work orders."
                        )
                    }
                }
            )
        }
    }

    fun selectPriority(priority: WorkOrderPriority?) {
        _uiState.update { it.copy(selectedPriority = priority) }
    }
}
