package com.smartgrid.technician.features.alerts.data

import android.content.ContentValues
import android.util.Log
import com.smartgrid.technician.core.database.SqlCipherLocalDb
import net.sqlcipher.Cursor
import net.sqlcipher.database.SQLiteDatabase

/**
 * Encrypted local database access object for grid anomaly alerts.
 */
interface AlertDao {
    fun insertAlertIfAbsent(alert: AlertEntity): Boolean
    fun upsertAlerts(alerts: List<AlertEntity>): Int
    fun getAllAlerts(): List<AlertEntity>
    fun getAlertById(alertId: String): AlertEntity?
    fun getAlertCount(): Int
    fun markAlertNotified(alertId: String): Boolean
    fun updateAlertStatus(alertId: String, status: AlertStatus): Boolean
    fun linkWorkOrder(alertId: String, workOrderId: String): Boolean
}

/**
 * SQLCipher-backed AlertDao reusing the app's AES-256 encrypted SQLite database.
 */
class SqlCipherAlertDao(
    private val localDb: SqlCipherLocalDb
) : AlertDao {

    @Volatile
    private var tablesEnsured = false

    companion object {
        private const val TAG = "SqlCipherAlertDao"

        const val TABLE_ALERTS = "grid_alerts"
        const val COL_ID = "alert_id"
        const val COL_ASSET_ID = "asset_id"
        const val COL_ASSET_NAME = "asset_name"
        const val COL_LOCATION = "substation_location"
        const val COL_ANOMALY_TYPE = "anomaly_type"
        const val COL_DESCRIPTION = "short_description"
        const val COL_TELEMETRY_VAL = "telemetry_value"
        const val COL_THRESHOLD = "expected_threshold"
        const val COL_PRIORITY = "priority"
        const val COL_DETECTED_AT = "detected_at"
        const val COL_AI_REC = "ai_recommendation"
        const val COL_STATUS = "status"
        const val COL_NOTIFIED = "notified"
        const val COL_LINKED_WO_ID = "linked_work_order_id"
        const val COL_MANUAL_TITLE = "manual_source_title"
        const val COL_MANUAL_PAGE = "manual_page_number"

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
                logErr("AlertDao SQLCipher operation failed: ${e.message}", e)
                defaultValue
            }
        }
    }

    private fun ensureTables(db: SQLiteDatabase) {
        if (tablesEnsured) return
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_ALERTS (
                $COL_ID TEXT PRIMARY KEY,
                $COL_ASSET_ID TEXT NOT NULL,
                $COL_ASSET_NAME TEXT NOT NULL,
                $COL_LOCATION TEXT NOT NULL,
                $COL_ANOMALY_TYPE TEXT NOT NULL,
                $COL_DESCRIPTION TEXT NOT NULL,
                $COL_TELEMETRY_VAL TEXT NOT NULL,
                $COL_THRESHOLD TEXT,
                $COL_PRIORITY TEXT NOT NULL,
                $COL_DETECTED_AT INTEGER NOT NULL,
                $COL_AI_REC TEXT,
                $COL_STATUS TEXT NOT NULL,
                $COL_NOTIFIED INTEGER NOT NULL DEFAULT 0,
                $COL_LINKED_WO_ID TEXT,
                $COL_MANUAL_TITLE TEXT,
                $COL_MANUAL_PAGE INTEGER
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS idx_grid_alerts_priority ON $TABLE_ALERTS ($COL_PRIORITY, $COL_DETECTED_AT)"
        )
        tablesEnsured = true
    }

    override fun insertAlertIfAbsent(alert: AlertEntity): Boolean = withDb(false) { db ->
        val rowId = db.insertWithOnConflict(
            TABLE_ALERTS,
            null,
            toContentValues(alert),
            SQLiteDatabase.CONFLICT_IGNORE
        )
        rowId != -1L
    }

    override fun upsertAlerts(alerts: List<AlertEntity>): Int = withDb(0) { db ->
        var inserted = 0
        db.beginTransaction()
        try {
            for (alert in alerts) {
                val rowId = db.insertWithOnConflict(
                    TABLE_ALERTS,
                    null,
                    toContentValues(alert),
                    SQLiteDatabase.CONFLICT_IGNORE
                )
                if (rowId != -1L) inserted++
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        inserted
    }

    override fun getAllAlerts(): List<AlertEntity> = withDb(emptyList()) { db ->
        val list = mutableListOf<AlertEntity>()
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery("SELECT * FROM $TABLE_ALERTS", null)
            while (cursor.moveToNext()) {
                list.add(readAlert(cursor))
            }
        } finally {
            cursor?.close()
        }
        list.sortedWith(compareBy({ it.priority.sortOrder }, { -it.detectedAt }))
    }

    override fun getAlertById(alertId: String): AlertEntity? = withDb(null) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(
                "SELECT * FROM $TABLE_ALERTS WHERE $COL_ID = ? LIMIT 1",
                arrayOf(alertId)
            )
            if (cursor.moveToFirst()) readAlert(cursor) else null
        } finally {
            cursor?.close()
        }
    }

    override fun getAlertCount(): Int = withDb(0) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery("SELECT COUNT(*) FROM $TABLE_ALERTS", null)
            if (cursor.moveToFirst()) cursor.getInt(0) else 0
        } finally {
            cursor?.close()
        }
    }

    override fun markAlertNotified(alertId: String): Boolean = withDb(false) { db ->
        val values = ContentValues().apply { put(COL_NOTIFIED, 1) }
        db.update(TABLE_ALERTS, values, "$COL_ID = ?", arrayOf(alertId)) > 0
    }

    override fun updateAlertStatus(alertId: String, status: AlertStatus): Boolean = withDb(false) { db ->
        val values = ContentValues().apply { put(COL_STATUS, status.name) }
        db.update(TABLE_ALERTS, values, "$COL_ID = ?", arrayOf(alertId)) > 0
    }

    override fun linkWorkOrder(alertId: String, workOrderId: String): Boolean = withDb(false) { db ->
        val values = ContentValues().apply {
            put(COL_LINKED_WO_ID, workOrderId)
            put(COL_STATUS, AlertStatus.WORK_ORDER_CREATED.name)
        }
        db.update(TABLE_ALERTS, values, "$COL_ID = ?", arrayOf(alertId)) > 0
    }

    private fun toContentValues(alert: AlertEntity): ContentValues = ContentValues().apply {
        put(COL_ID, alert.alertId)
        put(COL_ASSET_ID, alert.assetId)
        put(COL_ASSET_NAME, alert.assetName)
        put(COL_LOCATION, alert.substationLocation)
        put(COL_ANOMALY_TYPE, alert.anomalyType)
        put(COL_DESCRIPTION, alert.shortDescription)
        put(COL_TELEMETRY_VAL, alert.telemetryValue)
        if (alert.expectedThreshold != null) put(COL_THRESHOLD, alert.expectedThreshold) else putNull(COL_THRESHOLD)
        put(COL_PRIORITY, alert.priority.name)
        put(COL_DETECTED_AT, alert.detectedAt)
        if (alert.aiRecommendation != null) put(COL_AI_REC, alert.aiRecommendation) else putNull(COL_AI_REC)
        put(COL_STATUS, alert.status.name)
        put(COL_NOTIFIED, if (alert.notified) 1 else 0)
        if (alert.linkedWorkOrderId != null) put(COL_LINKED_WO_ID, alert.linkedWorkOrderId) else putNull(COL_LINKED_WO_ID)
        if (alert.manualSourceTitle != null) put(COL_MANUAL_TITLE, alert.manualSourceTitle) else putNull(COL_MANUAL_TITLE)
        if (alert.manualPageNumber != null) put(COL_MANUAL_PAGE, alert.manualPageNumber) else putNull(COL_MANUAL_PAGE)
    }

    private fun readAlert(cursor: Cursor): AlertEntity {
        val thresholdIdx = cursor.getColumnIndexOrThrow(COL_THRESHOLD)
        val aiIdx = cursor.getColumnIndexOrThrow(COL_AI_REC)
        val woIdx = cursor.getColumnIndexOrThrow(COL_LINKED_WO_ID)
        val manTitleIdx = cursor.getColumnIndexOrThrow(COL_MANUAL_TITLE)
        val manPageIdx = cursor.getColumnIndexOrThrow(COL_MANUAL_PAGE)

        return AlertEntity(
            alertId = cursor.getString(cursor.getColumnIndexOrThrow(COL_ID)),
            assetId = cursor.getString(cursor.getColumnIndexOrThrow(COL_ASSET_ID)),
            assetName = cursor.getString(cursor.getColumnIndexOrThrow(COL_ASSET_NAME)),
            substationLocation = cursor.getString(cursor.getColumnIndexOrThrow(COL_LOCATION)),
            anomalyType = cursor.getString(cursor.getColumnIndexOrThrow(COL_ANOMALY_TYPE)),
            shortDescription = cursor.getString(cursor.getColumnIndexOrThrow(COL_DESCRIPTION)),
            telemetryValue = cursor.getString(cursor.getColumnIndexOrThrow(COL_TELEMETRY_VAL)),
            expectedThreshold = if (cursor.isNull(thresholdIdx)) null else cursor.getString(thresholdIdx),
            priority = AlertPriority.fromKey(cursor.getString(cursor.getColumnIndexOrThrow(COL_PRIORITY))),
            detectedAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_DETECTED_AT)),
            aiRecommendation = if (cursor.isNull(aiIdx)) null else cursor.getString(aiIdx),
            status = AlertStatus.fromKey(cursor.getString(cursor.getColumnIndexOrThrow(COL_STATUS))),
            notified = cursor.getInt(cursor.getColumnIndexOrThrow(COL_NOTIFIED)) == 1,
            linkedWorkOrderId = if (cursor.isNull(woIdx)) null else cursor.getString(woIdx),
            manualSourceTitle = if (cursor.isNull(manTitleIdx)) null else cursor.getString(manTitleIdx),
            manualPageNumber = if (cursor.isNull(manPageIdx)) null else cursor.getInt(manPageIdx)
        )
    }
}
