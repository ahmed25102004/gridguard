package com.smartgrid.technician.features.tasks.domain

/**
 * Work order priority levels for field technician triage.
 */
enum class WorkOrderPriority(val displayName: String, val sortOrder: Int) {
    EMERGENCY("Emergency", 0),
    HIGH("High", 1),
    MEDIUM("Medium", 2),
    LOW("Low", 3);

    companion object {
        fun fromKey(key: String?): WorkOrderPriority {
            return entries.firstOrNull {
                it.name.equals(key, ignoreCase = true) ||
                    it.displayName.equals(key, ignoreCase = true)
            } ?: MEDIUM
        }
    }
}

/**
 * Enforced work order status flow:
 * ASSIGNED -> ACKNOWLEDGED -> IN_PROGRESS -> COMPLETED
 */
enum class WorkOrderStatus(val displayName: String, val stepIndex: Int) {
    ASSIGNED("Assigned", 0),
    ACKNOWLEDGED("Acknowledged", 1),
    IN_PROGRESS("In Progress", 2),
    COMPLETED("Completed", 3);

    /**
     * Returns the only valid next status in the strict workflow, or null if terminal.
     */
    fun nextStatus(): WorkOrderStatus? = when (this) {
        ASSIGNED -> ACKNOWLEDGED
        ACKNOWLEDGED -> IN_PROGRESS
        IN_PROGRESS -> COMPLETED
        COMPLETED -> null
    }

    /**
     * Action label shown to the technician for advancing to the next status.
     */
    fun nextActionLabel(): String? = when (this) {
        ASSIGNED -> "Acknowledge"
        ACKNOWLEDGED -> "Start Work (In Progress)"
        IN_PROGRESS -> "Mark Completed"
        COMPLETED -> null
    }

    /**
     * Enforces strict sequential transitions: Acknowledge -> In Progress -> Completed.
     */
    fun canTransitionTo(target: WorkOrderStatus): Boolean {
        return nextStatus() == target
    }

    companion object {
        fun fromKey(key: String?): WorkOrderStatus {
            return entries.firstOrNull {
                it.name.equals(key, ignoreCase = true) ||
                    it.displayName.equals(key, ignoreCase = true)
            } ?: ASSIGNED
        }
    }
}

/**
 * Field technician work order entity.
 */
data class WorkOrder(
    val id: String,
    val title: String,
    val assetId: String,
    val assetName: String,
    val assetSerialNumber: String,
    val kvaRating: Double?,
    val voltageClass: String?,
    val substationLocation: String,
    val issueDescription: String,
    val priority: WorkOrderPriority,
    val status: WorkOrderStatus,
    val scheduledDueDate: String,
    val assignedTechnicianId: String,
    val updatedAt: Long = System.currentTimeMillis()
) {
    val formattedKvaRating: String
        get() = if (kvaRating != null && kvaRating > 0) {
            if (kvaRating % 1.0 == 0.0) "${kvaRating.toLong()} kVA" else "%.1f kVA".format(kvaRating)
        } else {
            "N/A"
        }

    val formattedVoltageClass: String
        get() = voltageClass?.takeIf { it.isNotBlank() } ?: "N/A"
}

/**
 * Work log entry recorded by the technician for a specific work order.
 */
data class WorkLog(
    val id: String,
    val workOrderId: String,
    val technicianId: String,
    val laborHours: Double,
    val repairActions: String,
    val replacedComponents: String,
    val createdAt: Long = System.currentTimeMillis()
)

/**
 * Queued offline mutation with a UUID idempotency key to prevent duplicate processing.
 */
data class QueuedMutation(
    val idempotencyKey: String,
    val workOrderId: String,
    val mutationType: MutationType,
    val targetStatus: WorkOrderStatus? = null,
    val payloadJson: String,
    val createdAt: Long = System.currentTimeMillis(),
    val isSynced: Boolean = false
)

enum class MutationType {
    STATUS_TRANSITION,
    WORK_LOG_CREATE
}
