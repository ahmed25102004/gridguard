package com.smartgrid.technician.fakes

import com.smartgrid.technician.core.database.WorkOrderDao
import com.smartgrid.technician.features.tasks.domain.QueuedMutation
import com.smartgrid.technician.features.tasks.domain.WorkLog
import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus

/**
 * In-memory test double for WorkOrderDao supporting offline persistence,
 * work logs, and UUID idempotency key deduplication.
 */
class FakeWorkOrderDao : WorkOrderDao {

    private val workOrders = mutableMapOf<String, WorkOrder>()
    private val workLogs = mutableListOf<WorkLog>()
    private val mutationQueue = linkedMapOf<String, QueuedMutation>()

    override fun upsertWorkOrders(orders: List<WorkOrder>): Int {
        orders.forEach { workOrders[it.id] = it }
        return orders.size
    }

    override fun getAllWorkOrders(): List<WorkOrder> {
        return workOrders.values.sortedWith(
            compareBy({ it.priority.sortOrder }, { it.scheduledDueDate })
        )
    }

    override fun getWorkOrderById(id: String): WorkOrder? = workOrders[id]

    override fun getWorkOrderCount(): Int = workOrders.size

    override fun updateWorkOrderStatus(
        workOrderId: String,
        newStatus: WorkOrderStatus,
        updatedAt: Long
    ): Boolean {
        val existing = workOrders[workOrderId] ?: return false
        workOrders[workOrderId] = existing.copy(status = newStatus, updatedAt = updatedAt)
        return true
    }

    override fun insertWorkLog(workLog: WorkLog): Long {
        workLogs.removeAll { it.id == workLog.id }
        workLogs.add(workLog)
        return 1L
    }

    override fun getWorkLogsForOrder(workOrderId: String): List<WorkLog> {
        return workLogs.filter { it.workOrderId == workOrderId }
            .sortedByDescending { it.createdAt }
    }

    override fun enqueueMutation(mutation: QueuedMutation): Boolean {
        if (mutationQueue.containsKey(mutation.idempotencyKey)) {
            return false
        }
        mutationQueue[mutation.idempotencyKey] = mutation
        return true
    }

    override fun getPendingMutations(workOrderId: String?): List<QueuedMutation> {
        return mutationQueue.values.filter { !it.isSynced && (workOrderId == null || it.workOrderId == workOrderId) }
    }

    override fun markMutationSynced(idempotencyKey: String): Boolean {
        val existing = mutationQueue[idempotencyKey] ?: return false
        mutationQueue[idempotencyKey] = existing.copy(isSynced = true)
        return true
    }
}
