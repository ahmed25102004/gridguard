package com.smartgrid.technician.features.sync.data

import com.google.gson.Gson
import com.smartgrid.technician.core.database.WorkOrderDao
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.features.tasks.domain.MutationType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException

enum class SyncStatus(val label: String) {
    SYNCED("Synced"),
    SYNCING("Syncing"),
    PENDING_CHANGES("Pending Changes"),
    CONFLICT("Conflict Detected"),
    ERROR("Sync Error")
}

data class SyncUiState(
    val status: SyncStatus = SyncStatus.SYNCED,
    val pendingCount: Int = 0,
    val conflicts: List<SyncConflict> = emptyList(),
    val lastSyncedAt: Long? = null,
    val lastError: String? = null,
    val isOnline: Boolean = false
)

sealed class SyncPushResult {
    data class Success(val serverVersion: Long) : SyncPushResult()
    data class Conflict(
        val serverVersion: Long,
        val serverPayloadJson: String,
        val message: String
    ) : SyncPushResult()
    data class TransientError(val message: String) : SyncPushResult()
}

data class DeltaPullResponse(
    val serverTimestamp: Long,
    val updatedCount: Int
)

sealed class SyncRunResult {
    data class Completed(val syncedCount: Int, val conflictCount: Int, val failedCount: Int) : SyncRunResult()
    data class Skipped(val reason: String) : SyncRunResult()
}

/**
 * Clean abstraction for delta synchronization against the backend API.
 */
interface SyncRemoteDataSource {
    fun isConfigured(): Boolean
    suspend fun pushMutationDelta(mutation: SyncMutation): SyncPushResult
    suspend fun pullDeltaUpdates(sinceTimestamp: Long): Result<DeltaPullResponse>
}

/**
 * Configurable OkHttp delta sync integration point.
 * By default [syncEndpointBaseUrl] is null because the backend delta-sync API
 * is not deployed in this repository.
 */
class ConfigurableSyncRemoteDataSource(
    private val okHttpClient: OkHttpClient,
    private val tokenProvider: () -> String?,
    @Volatile var syncEndpointBaseUrl: String? = null,
    private val gson: Gson = Gson()
) : SyncRemoteDataSource {

    override fun isConfigured(): Boolean = !syncEndpointBaseUrl.isNullOrBlank()

    override suspend fun pushMutationDelta(mutation: SyncMutation): SyncPushResult =
        withContext(Dispatchers.IO) {
            val base = syncEndpointBaseUrl?.trim()?.trimEnd('/')
            if (base.isNullOrBlank()) {
                return@withContext SyncPushResult.TransientError(
                    "Sync endpoint is not configured; changes remain safely queued offline."
                )
            }

            val bodyJson = gson.toJson(
                mapOf(
                    "mutation_id" to mutation.id,
                    "entity_type" to mutation.entityType.name,
                    "entity_id" to mutation.entityId,
                    "mutation_type" to mutation.mutationType.name,
                    "local_version" to mutation.localVersion,
                    "payload" to mutation.payloadJson
                )
            )

            val requestBuilder = Request.Builder()
                .url("$base/sync/mutations")
                .post(bodyJson.toRequestBody("application/json; charset=utf-8".toMediaType()))
                .header("Idempotency-Key", mutation.id)

            tokenProvider()?.takeIf { it.isNotBlank() }?.let { token ->
                requestBuilder.header("Authorization", "Bearer $token")
            }

            try {
                okHttpClient.newCall(requestBuilder.build()).execute().use { response ->
                    when (response.code) {
                        in 200..299 -> {
                            SyncPushResult.Success(serverVersion = System.currentTimeMillis())
                        }
                        409 -> {
                            val serverBody = response.body?.string().orEmpty()
                            SyncPushResult.Conflict(
                                serverVersion = System.currentTimeMillis(),
                                serverPayloadJson = serverBody.ifBlank { "{}" },
                                message = "Record ${mutation.entityId} was modified on the server."
                            )
                        }
                        else -> {
                            SyncPushResult.TransientError("Server returned HTTP ${response.code}")
                        }
                    }
                }
            } catch (e: IOException) {
                SyncPushResult.TransientError("Network error during sync: ${e.message}")
            } catch (e: Exception) {
                SyncPushResult.TransientError("Unexpected sync error: ${e.message}")
            }
        }

    override suspend fun pullDeltaUpdates(sinceTimestamp: Long): Result<DeltaPullResponse> =
        withContext(Dispatchers.IO) {
            val base = syncEndpointBaseUrl?.trim()?.trimEnd('/')
                ?: return@withContext Result.failure(IllegalStateException("Sync endpoint not configured."))

            val requestBuilder = Request.Builder()
                .url("$base/sync/delta?since=$sinceTimestamp")
                .get()

            tokenProvider()?.takeIf { it.isNotBlank() }?.let { token ->
                requestBuilder.header("Authorization", "Bearer $token")
            }

            try {
                okHttpClient.newCall(requestBuilder.build()).execute().use { response ->
                    if (response.isSuccessful) {
                        Result.success(DeltaPullResponse(System.currentTimeMillis(), 0))
                    } else {
                        Result.failure(IOException("Delta pull failed with HTTP ${response.code}"))
                    }
                }
            } catch (e: Exception) {
                Result.failure(e)
            }
        }
}

/**
 * Offline-First Delta Sync Engine coordinating connectivity monitoring,
 * automatic background sync on reconnect, manual "Sync Now", and conflict resolution.
 */
interface SyncService {
    val syncState: StateFlow<SyncUiState>

    fun startMonitoring()
    fun stopMonitoring()
    fun enqueueWorkOrderEdit(workOrderId: String, payloadJson: String, localVersion: Long, id: String? = null): Boolean
    fun enqueueInspectionRecord(recordId: String, payloadJson: String, localVersion: Long, id: String? = null): Boolean
    fun enqueueTimeLog(workOrderId: String, payloadJson: String, localVersion: Long, id: String? = null): Boolean
    suspend fun syncNow(): SyncRunResult
    suspend fun resolveConflict(mutationId: String, resolution: ConflictResolution): Boolean
    fun refreshState()
}

class SyncServiceImpl(
    private val mutationQueue: MutationQueue,
    private val workOrderDao: WorkOrderDao,
    private val remoteDataSource: SyncRemoteDataSource,
    private val connectivityObserver: ConnectivityObserver,
    private val serviceScope: CoroutineScope,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO
) : SyncService {

    private val _syncState = MutableStateFlow(
        SyncUiState(isOnline = connectivityObserver.isConnected())
    )
    override val syncState: StateFlow<SyncUiState> = _syncState.asStateFlow()

    private val syncMutex = Mutex()
    private var monitorJob: Job? = null

    init {
        mutationQueue.resetInFlightSyncingToPending()
        refreshState()
    }

    override fun startMonitoring() {
        if (monitorJob?.isActive == true) return
        monitorJob = serviceScope.launch {
            var wasOnline = connectivityObserver.isConnected()
            connectivityObserver.observe().collect { status ->
                val isOnline = status == ConnectivityObserver.Status.AVAILABLE
                _syncState.update { it.copy(isOnline = isOnline) }
                if (isOnline && !wasOnline) {
                    // Automatically synchronize when connectivity returns
                    syncNow()
                }
                wasOnline = isOnline
            }
        }
    }

    override fun stopMonitoring() {
        monitorJob?.cancel()
        monitorJob = null
    }

    override fun enqueueWorkOrderEdit(
        workOrderId: String,
        payloadJson: String,
        localVersion: Long,
        id: String?
    ): Boolean {
        val mutation = SyncMutation(
            id = id ?: java.util.UUID.randomUUID().toString(),
            entityType = SyncEntityType.WORK_ORDER,
            entityId = workOrderId,
            mutationType = SyncMutationType.WORK_ORDER_EDIT,
            payloadJson = payloadJson,
            localVersion = localVersion
        )
        val ok = mutationQueue.enqueue(mutation)
        refreshState()
        return ok
    }

    override fun enqueueInspectionRecord(
        recordId: String,
        payloadJson: String,
        localVersion: Long,
        id: String?
    ): Boolean {
        val mutation = SyncMutation(
            id = id ?: java.util.UUID.randomUUID().toString(),
            entityType = SyncEntityType.INSPECTION_RECORD,
            entityId = recordId,
            mutationType = SyncMutationType.INSPECTION_RECORD,
            payloadJson = payloadJson,
            localVersion = localVersion
        )
        val ok = mutationQueue.enqueue(mutation)
        refreshState()
        return ok
    }

    override fun enqueueTimeLog(
        workOrderId: String,
        payloadJson: String,
        localVersion: Long,
        id: String?
    ): Boolean {
        val mutation = SyncMutation(
            id = id ?: java.util.UUID.randomUUID().toString(),
            entityType = SyncEntityType.TIME_LOG,
            entityId = workOrderId,
            mutationType = SyncMutationType.TIME_LOG,
            payloadJson = payloadJson,
            localVersion = localVersion
        )
        val ok = mutationQueue.enqueue(mutation)
        refreshState()
        return ok
    }

    override suspend fun syncNow(): SyncRunResult = withContext(ioDispatcher) {
        if (!connectivityObserver.isConnected()) {
            refreshState(lastError = "Offline — changes saved locally and will sync when online.")
            return@withContext SyncRunResult.Skipped("Device is offline.")
        }

        if (!remoteDataSource.isConfigured()) {
            importUnsyncedWorkOrderDaoMutations()
            refreshState(
                lastError = "Sync backend endpoint is not configured; pending mutations are preserved safely."
            )
            return@withContext SyncRunResult.Skipped("Sync remote endpoint not configured.")
        }

        syncMutex.withLock {
            importUnsyncedWorkOrderDaoMutations()
            val pending = mutationQueue.getPendingAndRetryable()

            _syncState.update {
                it.copy(
                    status = SyncStatus.SYNCING,
                    lastError = null
                )
            }

            var synced = 0
            var conflicts = 0
            var failed = 0
            var latestError: String? = null

            try {
                for (mutation in pending) {
                    if (!connectivityObserver.isConnected()) {
                        mutationQueue.resetInFlightSyncingToPending()
                        latestError = "Connection lost during synchronization."
                        break
                    }

                    mutationQueue.updateStatus(mutation.id, MutationSyncStatus.SYNCING)
                    when (val result = remoteDataSource.pushMutationDelta(mutation)) {
                        is SyncPushResult.Success -> {
                            mutationQueue.updateStatus(mutation.id, MutationSyncStatus.SYNCED)
                            workOrderDao.markMutationSynced(mutation.id)
                            synced++
                        }
                        is SyncPushResult.Conflict -> {
                            mutationQueue.markConflict(
                                mutationId = mutation.id,
                                serverVersion = result.serverVersion,
                                serverSnapshotJson = result.serverPayloadJson,
                                message = result.message
                            )
                            conflicts++
                        }
                        is SyncPushResult.TransientError -> {
                            mutationQueue.updateStatus(
                                mutationId = mutation.id,
                                status = MutationSyncStatus.FAILED,
                                error = result.message,
                                incrementRetry = true
                            )
                            latestError = result.message
                            failed++
                        }
                    }
                }

                // Pull delta updates since last watermark
                val lastWatermark = mutationQueue.getLastSyncTimestamp()
                remoteDataSource.pullDeltaUpdates(lastWatermark).onSuccess { delta ->
                    mutationQueue.setLastSyncTimestamp(delta.serverTimestamp)
                }

                val nowTs = if (failed == 0 && conflicts == 0) System.currentTimeMillis() else _syncState.value.lastSyncedAt
                refreshState(lastSyncedAt = nowTs, lastError = latestError)
                SyncRunResult.Completed(synced, conflicts, failed)
            } catch (e: CancellationException) {
                // Safe recovery if coroutine/sync is interrupted mid-flight
                mutationQueue.resetInFlightSyncingToPending()
                refreshState(lastError = "Synchronization interrupted; pending mutations preserved.")
                throw e
            } catch (e: Exception) {
                mutationQueue.resetInFlightSyncingToPending()
                refreshState(lastError = e.message ?: "Synchronization failed.")
                SyncRunResult.Completed(synced, conflicts, failed + 1)
            }
        }
    }

    override suspend fun resolveConflict(
        mutationId: String,
        resolution: ConflictResolution
    ): Boolean = withContext(ioDispatcher) {
        val ok = mutationQueue.resolveConflict(
            mutationId = mutationId,
            resolution = resolution,
            newLocalVersion = System.currentTimeMillis()
        )
        refreshState()
        if (ok && resolution == ConflictResolution.KEEP_LOCAL &&
            connectivityObserver.isConnected() &&
            remoteDataSource.isConfigured()
        ) {
            syncNow()
        }
        ok
    }

    private fun importUnsyncedWorkOrderDaoMutations() {
        val daoPending = workOrderDao.getPendingMutations()
        for (m in daoPending) {
            val type = when (m.mutationType) {
                MutationType.STATUS_TRANSITION -> SyncMutationType.WORK_ORDER_EDIT
                MutationType.WORK_LOG_CREATE -> SyncMutationType.TIME_LOG
            }
            val entityType = when (m.mutationType) {
                MutationType.STATUS_TRANSITION -> SyncEntityType.WORK_ORDER
                MutationType.WORK_LOG_CREATE -> SyncEntityType.TIME_LOG
            }
            mutationQueue.enqueue(
                SyncMutation(
                    id = m.idempotencyKey,
                    entityType = entityType,
                    entityId = m.workOrderId,
                    mutationType = type,
                    payloadJson = m.payloadJson,
                    localVersion = m.createdAt,
                    createdAt = m.createdAt
                )
            )
        }
    }

    override fun refreshState() {
        refreshState(
            lastSyncedAt = _syncState.value.lastSyncedAt,
            lastError = _syncState.value.lastError
        )
    }

    private fun refreshState(
        lastSyncedAt: Long? = _syncState.value.lastSyncedAt,
        lastError: String? = null
    ) {
        mutationQueue.refreshFlow()
        val pending = mutationQueue.getPendingAndRetryable()
        val daoPendingIds = workOrderDao.getPendingMutations().map { it.idempotencyKey }.toSet()
        val knownIds = mutationQueue.getAllMutations().map { it.id }.toSet()
        val unimportedDaoCount = daoPendingIds.count { it !in knownIds }

        val totalPending = pending.size + unimportedDaoCount
        val conflictModels = mutationQueue.getConflicts().map { m ->
            SyncConflict(
                mutationId = m.id,
                entityType = m.entityType,
                entityId = m.entityId,
                localPayloadJson = m.payloadJson,
                localVersion = m.localVersion,
                serverPayloadJson = m.serverSnapshotJson ?: "{}",
                serverVersion = m.serverVersion ?: 0L,
                message = m.lastError ?: "Version conflict detected."
            )
        }

        val status = when {
            conflictModels.isNotEmpty() -> SyncStatus.CONFLICT
            totalPending > 0 -> SyncStatus.PENDING_CHANGES
            lastError != null -> SyncStatus.ERROR
            else -> SyncStatus.SYNCED
        }

        _syncState.update {
            it.copy(
                status = status,
                pendingCount = totalPending,
                conflicts = conflictModels,
                lastSyncedAt = lastSyncedAt,
                lastError = lastError,
                isOnline = connectivityObserver.isConnected()
            )
        }
    }
}
