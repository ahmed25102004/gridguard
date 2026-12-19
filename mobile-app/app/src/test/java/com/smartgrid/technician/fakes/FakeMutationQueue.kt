package com.smartgrid.technician.fakes

import com.smartgrid.technician.features.sync.data.ConflictResolution
import com.smartgrid.technician.features.sync.data.MutationQueue
import com.smartgrid.technician.features.sync.data.MutationSyncStatus
import com.smartgrid.technician.features.sync.data.SyncMutation
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * In-memory test double for MutationQueue simulating persistent SQLCipher storage
 * across SyncService restarts.
 */
class FakeMutationQueue : MutationQueue {

    private val store = linkedMapOf<String, SyncMutation>()
    private var lastWatermark = 0L

    private val _mutationsFlow = MutableStateFlow<List<SyncMutation>>(emptyList())
    override val mutationsFlow: StateFlow<List<SyncMutation>> = _mutationsFlow.asStateFlow()

    override fun enqueue(mutation: SyncMutation): Boolean {
        if (store.containsKey(mutation.id)) return false
        store[mutation.id] = mutation
        refreshFlow()
        return true
    }

    override fun getPendingAndRetryable(): List<SyncMutation> {
        return store.values.filter {
            it.syncStatus == MutationSyncStatus.PENDING || it.syncStatus == MutationSyncStatus.FAILED
        }.sortedBy { it.createdAt }
    }

    override fun getConflicts(): List<SyncMutation> {
        return store.values.filter { it.syncStatus == MutationSyncStatus.CONFLICT }
    }

    override fun getAllMutations(): List<SyncMutation> {
        return store.values.sortedByDescending { it.createdAt }
    }

    override fun updateStatus(
        mutationId: String,
        status: MutationSyncStatus,
        error: String?,
        incrementRetry: Boolean
    ): Boolean {
        val existing = store[mutationId] ?: return false
        store[mutationId] = existing.copy(
            syncStatus = status,
            lastError = error,
            retryCount = if (incrementRetry) existing.retryCount + 1 else existing.retryCount
        )
        refreshFlow()
        return true
    }

    override fun markConflict(
        mutationId: String,
        serverVersion: Long,
        serverSnapshotJson: String,
        message: String
    ): Boolean {
        val existing = store[mutationId] ?: return false
        store[mutationId] = existing.copy(
            syncStatus = MutationSyncStatus.CONFLICT,
            serverVersion = serverVersion,
            serverSnapshotJson = serverSnapshotJson,
            lastError = message
        )
        refreshFlow()
        return true
    }

    override fun resolveConflict(
        mutationId: String,
        resolution: ConflictResolution,
        newLocalVersion: Long
    ): Boolean {
        val existing = store[mutationId] ?: return false
        store[mutationId] = when (resolution) {
            ConflictResolution.KEEP_LOCAL -> existing.copy(
                syncStatus = MutationSyncStatus.PENDING,
                localVersion = newLocalVersion,
                lastError = null
            )
            ConflictResolution.ACCEPT_SERVER -> existing.copy(
                syncStatus = MutationSyncStatus.SYNCED,
                lastError = null
            )
        }
        refreshFlow()
        return true
    }

    override fun resetInFlightSyncingToPending(): Int {
        var count = 0
        store.entries.forEach { (id, m) ->
            if (m.syncStatus == MutationSyncStatus.SYNCING) {
                store[id] = m.copy(syncStatus = MutationSyncStatus.PENDING)
                count++
            }
        }
        if (count > 0) refreshFlow()
        return count
    }

    override fun getLastSyncTimestamp(): Long = lastWatermark

    override fun setLastSyncTimestamp(timestamp: Long) {
        lastWatermark = timestamp
    }

    override fun refreshFlow() {
        _mutationsFlow.value = getAllMutations()
    }
}
