package com.smartgrid.technician.features.workorders.data

import com.google.gson.Gson
import com.smartgrid.technician.core.database.WorkOrderDao
import com.smartgrid.technician.features.alerts.data.AlertRepository
import com.smartgrid.technician.features.tasks.domain.MutationType
import com.smartgrid.technician.features.tasks.domain.QueuedMutation
import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

/**
 * Repository for Quick-Creating emergency Work Orders from anomaly alerts
 * and persisting them into the encrypted SQLCipher work order & mutation queue tables.
 */
interface WorkOrderRepository {
    suspend fun createWorkOrderFromAlert(
        alertId: String,
        assetId: String,
        assetName: String,
        substationLocation: String,
        title: String,
        repairNotes: String,
        priority: WorkOrderPriority,
        technicianId: String
    ): Result<WorkOrder>
}

class WorkOrderRepositoryImpl(
    private val workOrderDao: WorkOrderDao,
    private val alertRepository: AlertRepository,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
    private val gson: Gson = Gson()
) : WorkOrderRepository {

    override suspend fun createWorkOrderFromAlert(
        alertId: String,
        assetId: String,
        assetName: String,
        substationLocation: String,
        title: String,
        repairNotes: String,
        priority: WorkOrderPriority,
        technicianId: String
    ): Result<WorkOrder> = withContext(ioDispatcher) {
        try {
            val trimmedAsset = assetId.trim()
            val trimmedTitle = title.trim()
            val trimmedNotes = repairNotes.trim()

            if (trimmedAsset.isEmpty()) {
                return@withContext Result.failure(IllegalArgumentException("Asset identifier is required."))
            }
            if (trimmedTitle.isEmpty()) {
                return@withContext Result.failure(IllegalArgumentException("Work order title is required."))
            }
            if (trimmedNotes.isEmpty()) {
                return@withContext Result.failure(IllegalArgumentException("Recommended repair notes are required."))
            }

            // Prevent accidental duplicate Work Order for the same alert
            val existingAlert = alertRepository.getAlertById(alertId)
            if (existingAlert?.linkedWorkOrderId != null) {
                return@withContext Result.failure(
                    IllegalStateException(
                        "A Work Order (${existingAlert.linkedWorkOrderId}) already exists for alert $alertId."
                    )
                )
            }

            val now = System.currentTimeMillis()
            val workOrderId = "WO-EMG-${UUID.randomUUID().toString().take(8).uppercase(Locale.US)}"
            val dueDate = SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Date(now))

            val workOrder = WorkOrder(
                id = workOrderId,
                title = trimmedTitle,
                assetId = trimmedAsset,
                assetName = assetName.ifBlank { trimmedAsset },
                assetSerialNumber = trimmedAsset,
                kvaRating = null,
                voltageClass = null,
                substationLocation = substationLocation.ifBlank { "Assigned Substation" },
                issueDescription = trimmedNotes,
                priority = priority,
                status = WorkOrderStatus.ASSIGNED,
                scheduledDueDate = dueDate,
                assignedTechnicianId = technicianId.ifBlank { "tech_field_01" },
                updatedAt = now
            )

            val upserted = workOrderDao.upsertWorkOrders(listOf(workOrder))
            if (upserted <= 0) {
                return@withContext Result.failure(
                    IllegalStateException("Failed to save Work Order to encrypted local storage.")
                )
            }

            val payload = gson.toJson(
                mapOf(
                    "work_order_id" to workOrderId,
                    "originating_alert_id" to alertId,
                    "asset_id" to trimmedAsset,
                    "priority" to priority.name,
                    "repair_notes" to trimmedNotes,
                    "created_at" to now
                )
            )
            workOrderDao.enqueueMutation(
                QueuedMutation(
                    idempotencyKey = UUID.randomUUID().toString(),
                    workOrderId = workOrderId,
                    mutationType = MutationType.STATUS_TRANSITION,
                    targetStatus = WorkOrderStatus.ASSIGNED,
                    payloadJson = payload,
                    createdAt = now,
                    isSynced = false
                )
            )

            alertRepository.linkWorkOrderToAlert(alertId, workOrderId)

            Result.success(workOrder)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }
}
