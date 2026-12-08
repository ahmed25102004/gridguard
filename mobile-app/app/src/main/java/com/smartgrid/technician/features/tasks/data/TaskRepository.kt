package com.smartgrid.technician.features.tasks.data

import com.google.gson.Gson
import com.smartgrid.technician.core.database.WorkOrderDao
import com.smartgrid.technician.features.tasks.domain.MutationType
import com.smartgrid.technician.features.tasks.domain.QueuedMutation
import com.smartgrid.technician.features.tasks.domain.WorkLog
import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.UUID

/**
 * Repository managing technician work orders, strict status transitions,
 * work logs, and the offline SQLCipher mutation queue with UUID idempotency keys.
 */
interface TaskRepository {
    suspend fun seedInitialWorkOrdersIfEmpty(baseline: List<WorkOrder>)
    suspend fun getAssignedWorkOrders(): Result<List<WorkOrder>>
    suspend fun getWorkOrderById(id: String): Result<WorkOrder>
    suspend fun transitionWorkOrderStatus(
        workOrderId: String,
        targetStatus: WorkOrderStatus
    ): Result<WorkOrder>

    suspend fun saveWorkLog(
        workOrderId: String,
        technicianId: String,
        laborHours: Double,
        repairActions: String,
        replacedComponents: String
    ): Result<WorkLog>

    suspend fun getWorkLogsForOrder(workOrderId: String): Result<List<WorkLog>>
    suspend fun getPendingMutations(workOrderId: String? = null): List<QueuedMutation>
}

class TaskRepositoryImpl(
    private val workOrderDao: WorkOrderDao,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
    private val gson: Gson = Gson()
) : TaskRepository {

    override suspend fun seedInitialWorkOrdersIfEmpty(baseline: List<WorkOrder>) =
        withContext(ioDispatcher) {
            if (workOrderDao.getWorkOrderCount() == 0) {
                workOrderDao.upsertWorkOrders(baseline)
            }
            Unit
        }

    override suspend fun getAssignedWorkOrders(): Result<List<WorkOrder>> =
        withContext(ioDispatcher) {
            try {
                val orders = workOrderDao.getAllWorkOrders()
                Result.success(orders)
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    override suspend fun getWorkOrderById(id: String): Result<WorkOrder> =
        withContext(ioDispatcher) {
            try {
                val order = workOrderDao.getWorkOrderById(id)
                if (order != null) {
                    Result.success(order)
                } else {
                    Result.failure(NoSuchElementException("Work order $id not found in local cache."))
                }
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    override suspend fun transitionWorkOrderStatus(
        workOrderId: String,
        targetStatus: WorkOrderStatus
    ): Result<WorkOrder> = withContext(ioDispatcher) {
        try {
            val current = workOrderDao.getWorkOrderById(workOrderId)
                ?: return@withContext Result.failure(
                    NoSuchElementException("Work order $workOrderId not found.")
                )

            if (!current.status.canTransitionTo(targetStatus)) {
                return@withContext Result.failure(
                    IllegalStateException(
                        "Invalid status transition from ${current.status.displayName} to ${targetStatus.displayName}. " +
                            "Required flow: Acknowledge → In Progress → Completed."
                    )
                )
            }

            val now = System.currentTimeMillis()
            val updated = workOrderDao.updateWorkOrderStatus(
                workOrderId = workOrderId,
                newStatus = targetStatus,
                updatedAt = now
            )

            if (!updated) {
                return@withContext Result.failure(
                    IllegalStateException("Failed to persist status update locally.")
                )
            }

            val payload = gson.toJson(
                mapOf(
                    "work_order_id" to workOrderId,
                    "from_status" to current.status.name,
                    "to_status" to targetStatus.name,
                    "updated_at" to now
                )
            )

            val mutation = QueuedMutation(
                idempotencyKey = UUID.randomUUID().toString(),
                workOrderId = workOrderId,
                mutationType = MutationType.STATUS_TRANSITION,
                targetStatus = targetStatus,
                payloadJson = payload,
                createdAt = now,
                isSynced = false
            )
            workOrderDao.enqueueMutation(mutation)

            val refreshed = workOrderDao.getWorkOrderById(workOrderId)
                ?: current.copy(status = targetStatus, updatedAt = now)
            Result.success(refreshed)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    override suspend fun saveWorkLog(
        workOrderId: String,
        technicianId: String,
        laborHours: Double,
        repairActions: String,
        replacedComponents: String
    ): Result<WorkLog> = withContext(ioDispatcher) {
        try {
            if (laborHours <= 0.0) {
                return@withContext Result.failure(
                    IllegalArgumentException("Labor hours must be greater than zero.")
                )
            }
            if (repairActions.isBlank()) {
                return@withContext Result.failure(
                    IllegalArgumentException("Repair actions taken are required.")
                )
            }

            workOrderDao.getWorkOrderById(workOrderId)
                ?: return@withContext Result.failure(
                    NoSuchElementException("Work order $workOrderId not found.")
                )

            val now = System.currentTimeMillis()
            val log = WorkLog(
                id = "wl_${UUID.randomUUID()}",
                workOrderId = workOrderId,
                technicianId = technicianId.ifBlank { "technician_local" },
                laborHours = laborHours,
                repairActions = repairActions.trim(),
                replacedComponents = replacedComponents.trim().ifBlank { "None" },
                createdAt = now
            )

            val rowId = workOrderDao.insertWorkLog(log)
            if (rowId == -1L) {
                return@withContext Result.failure(
                    IllegalStateException("Failed to save work log to encrypted storage.")
                )
            }

            val mutation = QueuedMutation(
                idempotencyKey = UUID.randomUUID().toString(),
                workOrderId = workOrderId,
                mutationType = MutationType.WORK_LOG_CREATE,
                targetStatus = null,
                payloadJson = gson.toJson(log),
                createdAt = now,
                isSynced = false
            )
            workOrderDao.enqueueMutation(mutation)

            Result.success(log)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    override suspend fun getWorkLogsForOrder(workOrderId: String): Result<List<WorkLog>> =
        withContext(ioDispatcher) {
            try {
                Result.success(workOrderDao.getWorkLogsForOrder(workOrderId))
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    override suspend fun getPendingMutations(workOrderId: String?): List<QueuedMutation> =
        withContext(ioDispatcher) {
            workOrderDao.getPendingMutations(workOrderId)
        }
}
