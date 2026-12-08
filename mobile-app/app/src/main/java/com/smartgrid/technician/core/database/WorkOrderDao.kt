package com.smartgrid.technician.core.database

import android.content.ContentValues
import android.util.Log
import com.smartgrid.technician.features.tasks.domain.MutationType
import com.smartgrid.technician.features.tasks.domain.QueuedMutation
import com.smartgrid.technician.features.tasks.domain.WorkLog
import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus
import net.sqlcipher.Cursor
import net.sqlcipher.database.SQLiteDatabase

/**
 * Local encrypted database access object for work orders, work logs,
 * and the offline mutation queue with UUID idempotency keys.
 */
interface WorkOrderDao {
    fun upsertWorkOrders(orders: List<WorkOrder>): Int
    fun getAllWorkOrders(): List<WorkOrder>
    fun getWorkOrderById(id: String): WorkOrder?
    fun getWorkOrderCount(): Int
    fun updateWorkOrderStatus(workOrderId: String, newStatus: WorkOrderStatus, updatedAt: Long): Boolean

    fun insertWorkLog(workLog: WorkLog): Long
    fun getWorkLogsForOrder(workOrderId: String): List<WorkLog>

    fun enqueueMutation(mutation: QueuedMutation): Boolean
    fun getPendingMutations(workOrderId: String? = null): List<QueuedMutation>
    fun markMutationSynced(idempotencyKey: String): Boolean
}

/**
 * SQLCipher-backed implementation reusing the app's AES-256 encrypted database.
 */
class SqlCipherWorkOrderDao(
    private val localDb: SqlCipherLocalDb
) : WorkOrderDao {

    @Volatile
    private var tablesEnsured = false

    companion object {
        private const val TAG = "SqlCipherWorkOrderDao"

        const val TABLE_WORK_ORDERS = "work_orders"
        const val COL_WO_ID = "id"
        const val COL_WO_TITLE = "title"
        const val COL_WO_ASSET_ID = "asset_id"
        const val COL_WO_ASSET_NAME = "asset_name"
        const val COL_WO_ASSET_SERIAL = "asset_serial_number"
        const val COL_WO_KVA = "kva_rating"
        const val COL_WO_VOLTAGE = "voltage_class"
        const val COL_WO_LOCATION = "substation_location"
        const val COL_WO_ISSUE = "issue_description"
        const val COL_WO_PRIORITY = "priority"
        const val COL_WO_STATUS = "status"
        const val COL_WO_DUE_DATE = "scheduled_due_date"
        const val COL_WO_TECH_ID = "assigned_technician_id"
        const val COL_WO_UPDATED_AT = "updated_at"

        const val TABLE_WORK_LOGS = "work_logs"
        const val COL_WL_ID = "id"
        const val COL_WL_WO_ID = "work_order_id"
        const val COL_WL_TECH_ID = "technician_id"
        const val COL_WL_HOURS = "labor_hours"
        const val COL_WL_ACTIONS = "repair_actions"
        const val COL_WL_COMPONENTS = "replaced_components"
        const val COL_WL_CREATED_AT = "created_at"

        const val TABLE_MUTATION_QUEUE = "offline_mutation_queue"
        const val COL_MQ_KEY = "idempotency_key"
        const val COL_MQ_WO_ID = "work_order_id"
        const val COL_MQ_TYPE = "mutation_type"
        const val COL_MQ_TARGET_STATUS = "target_status"
        const val COL_MQ_PAYLOAD = "payload_json"
        const val COL_MQ_CREATED_AT = "created_at"
        const val COL_MQ_IS_SYNCED = "is_synced"

        private fun logErr(msg: String, tr: Throwable? = null) {
            try {
                if (tr != null) Log.e(TAG, msg, tr) else Log.e(TAG, msg)
            } catch (_: Throwable) {}
        }
    }

    private inline fun <T> withDb(defaultValue: T, block: (SQLiteDatabase) -> T): T {
        val db = localDb.getEncryptedDatabase() ?: return defaultValue
        return synchronized(localDb) {
            ensureTables(db)
            try {
                block(db)
            } catch (e: Exception) {
                logErr("WorkOrderDao SQLCipher operation failed: ${e.message}", e)
                defaultValue
            }
        }
    }

    private fun ensureTables(db: SQLiteDatabase) {
        if (tablesEnsured) return
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_WORK_ORDERS (
                $COL_WO_ID TEXT PRIMARY KEY,
                $COL_WO_TITLE TEXT NOT NULL,
                $COL_WO_ASSET_ID TEXT NOT NULL,
                $COL_WO_ASSET_NAME TEXT NOT NULL,
                $COL_WO_ASSET_SERIAL TEXT NOT NULL,
                $COL_WO_KVA REAL,
                $COL_WO_VOLTAGE TEXT,
                $COL_WO_LOCATION TEXT NOT NULL,
                $COL_WO_ISSUE TEXT NOT NULL,
                $COL_WO_PRIORITY TEXT NOT NULL,
                $COL_WO_STATUS TEXT NOT NULL,
                $COL_WO_DUE_DATE TEXT NOT NULL,
                $COL_WO_TECH_ID TEXT NOT NULL,
                $COL_WO_UPDATED_AT INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_WORK_LOGS (
                $COL_WL_ID TEXT PRIMARY KEY,
                $COL_WL_WO_ID TEXT NOT NULL,
                $COL_WL_TECH_ID TEXT NOT NULL,
                $COL_WL_HOURS REAL NOT NULL,
                $COL_WL_ACTIONS TEXT NOT NULL,
                $COL_WL_COMPONENTS TEXT NOT NULL,
                $COL_WL_CREATED_AT INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS idx_work_logs_wo_id ON $TABLE_WORK_LOGS ($COL_WL_WO_ID)"
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_MUTATION_QUEUE (
                $COL_MQ_KEY TEXT PRIMARY KEY,
                $COL_MQ_WO_ID TEXT NOT NULL,
                $COL_MQ_TYPE TEXT NOT NULL,
                $COL_MQ_TARGET_STATUS TEXT,
                $COL_MQ_PAYLOAD TEXT NOT NULL,
                $COL_MQ_CREATED_AT INTEGER NOT NULL,
                $COL_MQ_IS_SYNCED INTEGER NOT NULL DEFAULT 0
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS idx_mutation_queue_wo_id ON $TABLE_MUTATION_QUEUE ($COL_MQ_WO_ID, $COL_MQ_IS_SYNCED)"
        )
        tablesEnsured = true
    }

    override fun upsertWorkOrders(orders: List<WorkOrder>): Int = withDb(0) { db ->
        var count = 0
        db.beginTransaction()
        try {
            for (order in orders) {
                val values = ContentValues().apply {
                    put(COL_WO_ID, order.id)
                    put(COL_WO_TITLE, order.title)
                    put(COL_WO_ASSET_ID, order.assetId)
                    put(COL_WO_ASSET_NAME, order.assetName)
                    put(COL_WO_ASSET_SERIAL, order.assetSerialNumber)
                    if (order.kvaRating != null) put(COL_WO_KVA, order.kvaRating) else putNull(COL_WO_KVA)
                    if (order.voltageClass != null) put(COL_WO_VOLTAGE, order.voltageClass) else putNull(COL_WO_VOLTAGE)
                    put(COL_WO_LOCATION, order.substationLocation)
                    put(COL_WO_ISSUE, order.issueDescription)
                    put(COL_WO_PRIORITY, order.priority.name)
                    put(COL_WO_STATUS, order.status.name)
                    put(COL_WO_DUE_DATE, order.scheduledDueDate)
                    put(COL_WO_TECH_ID, order.assignedTechnicianId)
                    put(COL_WO_UPDATED_AT, order.updatedAt)
                }
                val rowId = db.insertWithOnConflict(
                    TABLE_WORK_ORDERS,
                    null,
                    values,
                    SQLiteDatabase.CONFLICT_REPLACE
                )
                if (rowId != -1L) count++
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        count
    }

    override fun getAllWorkOrders(): List<WorkOrder> = withDb(emptyList()) { db ->
        val list = mutableListOf<WorkOrder>()
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery("SELECT * FROM $TABLE_WORK_ORDERS", null)
            while (cursor.moveToNext()) {
                list.add(readWorkOrder(cursor))
            }
        } finally {
            cursor?.close()
        }
        list.sortedWith(compareBy({ it.priority.sortOrder }, { it.scheduledDueDate }))
    }

    override fun getWorkOrderById(id: String): WorkOrder? = withDb(null) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(
                "SELECT * FROM $TABLE_WORK_ORDERS WHERE $COL_WO_ID = ? LIMIT 1",
                arrayOf(id)
            )
            if (cursor.moveToFirst()) readWorkOrder(cursor) else null
        } finally {
            cursor?.close()
        }
    }

    override fun getWorkOrderCount(): Int = withDb(0) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery("SELECT COUNT(*) FROM $TABLE_WORK_ORDERS", null)
            if (cursor.moveToFirst()) cursor.getInt(0) else 0
        } finally {
            cursor?.close()
        }
    }

    override fun updateWorkOrderStatus(
        workOrderId: String,
        newStatus: WorkOrderStatus,
        updatedAt: Long
    ): Boolean = withDb(false) { db ->
        val values = ContentValues().apply {
            put(COL_WO_STATUS, newStatus.name)
            put(COL_WO_UPDATED_AT, updatedAt)
        }
        val rows = db.update(
            TABLE_WORK_ORDERS,
            values,
            "$COL_WO_ID = ?",
            arrayOf(workOrderId)
        )
        rows > 0
    }

    override fun insertWorkLog(workLog: WorkLog): Long = withDb(-1L) { db ->
        val values = ContentValues().apply {
            put(COL_WL_ID, workLog.id)
            put(COL_WL_WO_ID, workLog.workOrderId)
            put(COL_WL_TECH_ID, workLog.technicianId)
            put(COL_WL_HOURS, workLog.laborHours)
            put(COL_WL_ACTIONS, workLog.repairActions)
            put(COL_WL_COMPONENTS, workLog.replacedComponents)
            put(COL_WL_CREATED_AT, workLog.createdAt)
        }
        db.insertWithOnConflict(
            TABLE_WORK_LOGS,
            null,
            values,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    override fun getWorkLogsForOrder(workOrderId: String): List<WorkLog> = withDb(emptyList()) { db ->
        val logs = mutableListOf<WorkLog>()
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(
                "SELECT * FROM $TABLE_WORK_LOGS WHERE $COL_WL_WO_ID = ? ORDER BY $COL_WL_CREATED_AT DESC",
                arrayOf(workOrderId)
            )
            while (cursor.moveToNext()) {
                logs.add(
                    WorkLog(
                        id = cursor.getString(cursor.getColumnIndexOrThrow(COL_WL_ID)),
                        workOrderId = cursor.getString(cursor.getColumnIndexOrThrow(COL_WL_WO_ID)),
                        technicianId = cursor.getString(cursor.getColumnIndexOrThrow(COL_WL_TECH_ID)),
                        laborHours = cursor.getDouble(cursor.getColumnIndexOrThrow(COL_WL_HOURS)),
                        repairActions = cursor.getString(cursor.getColumnIndexOrThrow(COL_WL_ACTIONS)),
                        replacedComponents = cursor.getString(cursor.getColumnIndexOrThrow(COL_WL_COMPONENTS)),
                        createdAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_WL_CREATED_AT))
                    )
                )
            }
        } finally {
            cursor?.close()
        }
        logs
    }

    override fun enqueueMutation(mutation: QueuedMutation): Boolean = withDb(false) { db ->
        val values = ContentValues().apply {
            put(COL_MQ_KEY, mutation.idempotencyKey)
            put(COL_MQ_WO_ID, mutation.workOrderId)
            put(COL_MQ_TYPE, mutation.mutationType.name)
            if (mutation.targetStatus != null) {
                put(COL_MQ_TARGET_STATUS, mutation.targetStatus.name)
            } else {
                putNull(COL_MQ_TARGET_STATUS)
            }
            put(COL_MQ_PAYLOAD, mutation.payloadJson)
            put(COL_MQ_CREATED_AT, mutation.createdAt)
            put(COL_MQ_IS_SYNCED, if (mutation.isSynced) 1 else 0)
        }
        // CONFLICT_IGNORE enforces UUID idempotency key deduplication at the DB level
        val rowId = db.insertWithOnConflict(
            TABLE_MUTATION_QUEUE,
            null,
            values,
            SQLiteDatabase.CONFLICT_IGNORE
        )
        rowId != -1L
    }

    override fun getPendingMutations(workOrderId: String?): List<QueuedMutation> = withDb(emptyList()) { db ->
        val mutations = mutableListOf<QueuedMutation>()
        var cursor: Cursor? = null
        try {
            val sql = if (workOrderId != null) {
                "SELECT * FROM $TABLE_MUTATION_QUEUE WHERE $COL_MQ_IS_SYNCED = 0 AND $COL_MQ_WO_ID = ? ORDER BY $COL_MQ_CREATED_AT ASC"
            } else {
                "SELECT * FROM $TABLE_MUTATION_QUEUE WHERE $COL_MQ_IS_SYNCED = 0 ORDER BY $COL_MQ_CREATED_AT ASC"
            }
            val args = if (workOrderId != null) arrayOf(workOrderId) else null
            cursor = db.rawQuery(sql, args)
            while (cursor.moveToNext()) {
                val targetIdx = cursor.getColumnIndexOrThrow(COL_MQ_TARGET_STATUS)
                val targetName = if (cursor.isNull(targetIdx)) null else cursor.getString(targetIdx)
                mutations.add(
                    QueuedMutation(
                        idempotencyKey = cursor.getString(cursor.getColumnIndexOrThrow(COL_MQ_KEY)),
                        workOrderId = cursor.getString(cursor.getColumnIndexOrThrow(COL_MQ_WO_ID)),
                        mutationType = MutationType.valueOf(cursor.getString(cursor.getColumnIndexOrThrow(COL_MQ_TYPE))),
                        targetStatus = targetName?.let { WorkOrderStatus.fromKey(it) },
                        payloadJson = cursor.getString(cursor.getColumnIndexOrThrow(COL_MQ_PAYLOAD)),
                        createdAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_MQ_CREATED_AT)),
                        isSynced = cursor.getInt(cursor.getColumnIndexOrThrow(COL_MQ_IS_SYNCED)) == 1
                    )
                )
            }
        } finally {
            cursor?.close()
        }
        mutations
    }

    override fun markMutationSynced(idempotencyKey: String): Boolean = withDb(false) { db ->
        val values = ContentValues().apply {
            put(COL_MQ_IS_SYNCED, 1)
        }
        val rows = db.update(
            TABLE_MUTATION_QUEUE,
            values,
            "$COL_MQ_KEY = ?",
            arrayOf(idempotencyKey)
        )
        rows > 0
    }

    private fun readWorkOrder(cursor: Cursor): WorkOrder {
        val kvaIdx = cursor.getColumnIndexOrThrow(COL_WO_KVA)
        val voltIdx = cursor.getColumnIndexOrThrow(COL_WO_VOLTAGE)
        return WorkOrder(
            id = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_ID)),
            title = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_TITLE)),
            assetId = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_ASSET_ID)),
            assetName = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_ASSET_NAME)),
            assetSerialNumber = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_ASSET_SERIAL)),
            kvaRating = if (cursor.isNull(kvaIdx)) null else cursor.getDouble(kvaIdx),
            voltageClass = if (cursor.isNull(voltIdx)) null else cursor.getString(voltIdx),
            substationLocation = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_LOCATION)),
            issueDescription = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_ISSUE)),
            priority = WorkOrderPriority.fromKey(cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_PRIORITY))),
            status = WorkOrderStatus.fromKey(cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_STATUS))),
            scheduledDueDate = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_DUE_DATE)),
            assignedTechnicianId = cursor.getString(cursor.getColumnIndexOrThrow(COL_WO_TECH_ID)),
            updatedAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_WO_UPDATED_AT))
        )
    }
}
