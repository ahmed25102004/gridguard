package com.smartgrid.technician.features.sync.data

import android.content.ContentValues
import android.util.Log
import com.smartgrid.technician.core.database.SqlCipherLocalDb
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import net.sqlcipher.Cursor
import net.sqlcipher.database.SQLiteDatabase
import java.util.UUID

enum class SyncEntityType {
    WORK_ORDER,
    INSPECTION_RECORD,
    TIME_LOG
}

enum class SyncMutationType {
    WORK_ORDER_EDIT,
    INSPECTION_RECORD,
    TIME_LOG
}

enum class MutationSyncStatus {
    PENDING,
    SYNCING,
    SYNCED,
    CONFLICT,
    FAILED
}

enum class ConflictResolution {
    KEEP_LOCAL,
    ACCEPT_SERVER
}

/**
 * Persistent offline mutation record stored in encrypted SQLCipher storage.
 */
data class SyncMutation(
    val id: String = UUID.randomUUID().toString(),
    val entityType: SyncEntityType,
    val entityId: String,
    val mutationType: SyncMutationType,
    val payloadJson: String,
    val localVersion: Long,
    val createdAt: Long = System.currentTimeMillis(),
    val syncStatus: MutationSyncStatus = MutationSyncStatus.PENDING,
    val retryCount: Int = 0,
    val lastError: String? = null,
    val serverSnapshotJson: String? = null,
    val serverVersion: Long? = null
)

data class SyncConflict(
    val mutationId: String,
    val entityType: SyncEntityType,
    val entityId: String,
    val localPayloadJson: String,
    val localVersion: Long,
    val serverPayloadJson: String,
    val serverVersion: Long,
    val message: String
)

/**
 * Persistent local mutation queue for offline-first delta synchronization.
 */
interface MutationQueue {
    val mutationsFlow: StateFlow<List<SyncMutation>>

    fun enqueue(mutation: SyncMutation): Boolean
    fun getPendingAndRetryable(): List<SyncMutation>
    fun getConflicts(): List<SyncMutation>
    fun getAllMutations(): List<SyncMutation>
    fun updateStatus(
        mutationId: String,
        status: MutationSyncStatus,
        error: String? = null,
        incrementRetry: Boolean = false
    ): Boolean
    fun markConflict(
        mutationId: String,
        serverVersion: Long,
        serverSnapshotJson: String,
        message: String
    ): Boolean
    fun resolveConflict(mutationId: String, resolution: ConflictResolution, newLocalVersion: Long): Boolean
    fun resetInFlightSyncingToPending(): Int
    fun getLastSyncTimestamp(): Long
    fun setLastSyncTimestamp(timestamp: Long)
    fun refreshFlow()
}

/**
 * SQLCipher AES-256 encrypted implementation of [MutationQueue] reusing [SqlCipherLocalDb].
 */
class SqlCipherMutationQueue(
    private val localDb: SqlCipherLocalDb
) : MutationQueue {

    @Volatile
    private var tablesEnsured = false

    private val _mutationsFlow = MutableStateFlow<List<SyncMutation>>(emptyList())
    override val mutationsFlow: StateFlow<List<SyncMutation>> = _mutationsFlow.asStateFlow()

    companion object {
        private const val TAG = "SqlCipherMutationQueue"

        const val TABLE_SYNC_MUTATIONS = "sync_mutation_queue"
        const val COL_ID = "id"
        const val COL_ENTITY_TYPE = "entity_type"
        const val COL_ENTITY_ID = "entity_id"
        const val COL_MUTATION_TYPE = "mutation_type"
        const val COL_PAYLOAD_JSON = "payload_json"
        const val COL_LOCAL_VERSION = "local_version"
        const val COL_CREATED_AT = "created_at"
        const val COL_SYNC_STATUS = "sync_status"
        const val COL_RETRY_COUNT = "retry_count"
        const val COL_LAST_ERROR = "last_error"
        const val COL_SERVER_SNAPSHOT = "server_snapshot_json"
        const val COL_SERVER_VERSION = "server_version"

        const val TABLE_SYNC_META = "sync_metadata"
        const val COL_META_KEY = "meta_key"
        const val COL_META_VAL = "meta_value"
        const val KEY_LAST_DELTA_SYNC = "last_delta_sync_ts"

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
                logErr("MutationQueue SQLCipher operation failed: ${e.message}", e)
                defaultValue
            }
        }
    }

    private fun ensureTables(db: SQLiteDatabase) {
        if (tablesEnsured) return
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_SYNC_MUTATIONS (
                $COL_ID TEXT PRIMARY KEY,
                $COL_ENTITY_TYPE TEXT NOT NULL,
                $COL_ENTITY_ID TEXT NOT NULL,
                $COL_MUTATION_TYPE TEXT NOT NULL,
                $COL_PAYLOAD_JSON TEXT NOT NULL,
                $COL_LOCAL_VERSION INTEGER NOT NULL,
                $COL_CREATED_AT INTEGER NOT NULL,
                $COL_SYNC_STATUS TEXT NOT NULL,
                $COL_RETRY_COUNT INTEGER NOT NULL DEFAULT 0,
                $COL_LAST_ERROR TEXT,
                $COL_SERVER_SNAPSHOT TEXT,
                $COL_SERVER_VERSION INTEGER
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS idx_sync_mutations_status ON $TABLE_SYNC_MUTATIONS ($COL_SYNC_STATUS, $COL_CREATED_AT)"
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_SYNC_META (
                $COL_META_KEY TEXT PRIMARY KEY,
                $COL_META_VAL TEXT NOT NULL
            )
            """.trimIndent()
        )
        tablesEnsured = true
    }

    override fun enqueue(mutation: SyncMutation): Boolean {
        val inserted = withDb(false) { db ->
            val values = ContentValues().apply {
                put(COL_ID, mutation.id)
                put(COL_ENTITY_TYPE, mutation.entityType.name)
                put(COL_ENTITY_ID, mutation.entityId)
                put(COL_MUTATION_TYPE, mutation.mutationType.name)
                put(COL_PAYLOAD_JSON, mutation.payloadJson)
                put(COL_LOCAL_VERSION, mutation.localVersion)
                put(COL_CREATED_AT, mutation.createdAt)
                put(COL_SYNC_STATUS, mutation.syncStatus.name)
                put(COL_RETRY_COUNT, mutation.retryCount)
                if (mutation.lastError != null) put(COL_LAST_ERROR, mutation.lastError) else putNull(COL_LAST_ERROR)
                if (mutation.serverSnapshotJson != null) put(COL_SERVER_SNAPSHOT, mutation.serverSnapshotJson) else putNull(COL_SERVER_SNAPSHOT)
                if (mutation.serverVersion != null) put(COL_SERVER_VERSION, mutation.serverVersion) else putNull(COL_SERVER_VERSION)
            }
            // CONFLICT_IGNORE prevents duplicate submissions for the same unique mutation ID
            db.insertWithOnConflict(
                TABLE_SYNC_MUTATIONS,
                null,
                values,
                SQLiteDatabase.CONFLICT_IGNORE
            ) != -1L
        }
        if (inserted) refreshFlow()
        return inserted
    }

    override fun getPendingAndRetryable(): List<SyncMutation> = withDb(emptyList()) { db ->
        queryMutations(
            db,
            "SELECT * FROM $TABLE_SYNC_MUTATIONS WHERE $COL_SYNC_STATUS IN (?, ?) ORDER BY $COL_CREATED_AT ASC",
            arrayOf(MutationSyncStatus.PENDING.name, MutationSyncStatus.FAILED.name)
        )
    }

    override fun getConflicts(): List<SyncMutation> = withDb(emptyList()) { db ->
        queryMutations(
            db,
            "SELECT * FROM $TABLE_SYNC_MUTATIONS WHERE $COL_SYNC_STATUS = ? ORDER BY $COL_CREATED_AT ASC",
            arrayOf(MutationSyncStatus.CONFLICT.name)
        )
    }

    override fun getAllMutations(): List<SyncMutation> = withDb(emptyList()) { db ->
        queryMutations(
            db,
            "SELECT * FROM $TABLE_SYNC_MUTATIONS ORDER BY $COL_CREATED_AT DESC",
            null
        )
    }

    override fun updateStatus(
        mutationId: String,
        status: MutationSyncStatus,
        error: String?,
        incrementRetry: Boolean
    ): Boolean {
        val updated = withDb(false) { db ->
            val values = ContentValues().apply {
                put(COL_SYNC_STATUS, status.name)
                if (error != null) put(COL_LAST_ERROR, error) else putNull(COL_LAST_ERROR)
            }
            val rows = db.update(TABLE_SYNC_MUTATIONS, values, "$COL_ID = ?", arrayOf(mutationId))
            if (rows > 0 && incrementRetry) {
                db.execSQL(
                    "UPDATE $TABLE_SYNC_MUTATIONS SET $COL_RETRY_COUNT = $COL_RETRY_COUNT + 1 WHERE $COL_ID = ?",
                    arrayOf(mutationId)
                )
            }
            rows > 0
        }
        if (updated) refreshFlow()
        return updated
    }

    override fun markConflict(
        mutationId: String,
        serverVersion: Long,
        serverSnapshotJson: String,
        message: String
    ): Boolean {
        val updated = withDb(false) { db ->
            val values = ContentValues().apply {
                put(COL_SYNC_STATUS, MutationSyncStatus.CONFLICT.name)
                put(COL_SERVER_VERSION, serverVersion)
                put(COL_SERVER_SNAPSHOT, serverSnapshotJson)
                put(COL_LAST_ERROR, message)
            }
            db.update(TABLE_SYNC_MUTATIONS, values, "$COL_ID = ?", arrayOf(mutationId)) > 0
        }
        if (updated) refreshFlow()
        return updated
    }

    override fun resolveConflict(
        mutationId: String,
        resolution: ConflictResolution,
        newLocalVersion: Long
    ): Boolean {
        val updated = withDb(false) { db ->
            val values = ContentValues().apply {
                when (resolution) {
                    ConflictResolution.KEEP_LOCAL -> {
                        put(COL_SYNC_STATUS, MutationSyncStatus.PENDING.name)
                        put(COL_LOCAL_VERSION, newLocalVersion)
                        putNull(COL_LAST_ERROR)
                    }
                    ConflictResolution.ACCEPT_SERVER -> {
                        put(COL_SYNC_STATUS, MutationSyncStatus.SYNCED.name)
                        putNull(COL_LAST_ERROR)
                    }
                }
            }
            db.update(TABLE_SYNC_MUTATIONS, values, "$COL_ID = ?", arrayOf(mutationId)) > 0
        }
        if (updated) refreshFlow()
        return updated
    }

    override fun resetInFlightSyncingToPending(): Int {
        val count = withDb(0) { db ->
            val values = ContentValues().apply { put(COL_SYNC_STATUS, MutationSyncStatus.PENDING.name) }
            db.update(
                TABLE_SYNC_MUTATIONS,
                values,
                "$COL_SYNC_STATUS = ?",
                arrayOf(MutationSyncStatus.SYNCING.name)
            )
        }
        if (count > 0) refreshFlow()
        return count
    }

    override fun getLastSyncTimestamp(): Long = withDb(0L) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(
                "SELECT $COL_META_VAL FROM $TABLE_SYNC_META WHERE $COL_META_KEY = ? LIMIT 1",
                arrayOf(KEY_LAST_DELTA_SYNC)
            )
            if (cursor.moveToFirst()) cursor.getString(0).toLongOrNull() ?: 0L else 0L
        } finally {
            cursor?.close()
        }
    }

    override fun setLastSyncTimestamp(timestamp: Long) {
        withDb(Unit) { db ->
            val values = ContentValues().apply {
                put(COL_META_KEY, KEY_LAST_DELTA_SYNC)
                put(COL_META_VAL, timestamp.toString())
            }
            db.insertWithOnConflict(
                TABLE_SYNC_META,
                null,
                values,
                SQLiteDatabase.CONFLICT_REPLACE
            )
        }
    }

    override fun refreshFlow() {
        _mutationsFlow.value = getAllMutations()
    }

    private fun queryMutations(
        db: SQLiteDatabase,
        sql: String,
        args: Array<String>?
    ): List<SyncMutation> {
        val list = mutableListOf<SyncMutation>()
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(sql, args)
            while (cursor.moveToNext()) {
                val errIdx = cursor.getColumnIndexOrThrow(COL_LAST_ERROR)
                val srvSnapIdx = cursor.getColumnIndexOrThrow(COL_SERVER_SNAPSHOT)
                val srvVerIdx = cursor.getColumnIndexOrThrow(COL_SERVER_VERSION)
                list.add(
                    SyncMutation(
                        id = cursor.getString(cursor.getColumnIndexOrThrow(COL_ID)),
                        entityType = SyncEntityType.valueOf(cursor.getString(cursor.getColumnIndexOrThrow(COL_ENTITY_TYPE))),
                        entityId = cursor.getString(cursor.getColumnIndexOrThrow(COL_ENTITY_ID)),
                        mutationType = SyncMutationType.valueOf(cursor.getString(cursor.getColumnIndexOrThrow(COL_MUTATION_TYPE))),
                        payloadJson = cursor.getString(cursor.getColumnIndexOrThrow(COL_PAYLOAD_JSON)),
                        localVersion = cursor.getLong(cursor.getColumnIndexOrThrow(COL_LOCAL_VERSION)),
                        createdAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_CREATED_AT)),
                        syncStatus = MutationSyncStatus.valueOf(cursor.getString(cursor.getColumnIndexOrThrow(COL_SYNC_STATUS))),
                        retryCount = cursor.getInt(cursor.getColumnIndexOrThrow(COL_RETRY_COUNT)),
                        lastError = if (cursor.isNull(errIdx)) null else cursor.getString(errIdx),
                        serverSnapshotJson = if (cursor.isNull(srvSnapIdx)) null else cursor.getString(srvSnapIdx),
                        serverVersion = if (cursor.isNull(srvVerIdx)) null else cursor.getLong(srvVerIdx)
                    )
                )
            }
        } finally {
            cursor?.close()
        }
        return list
    }
}
