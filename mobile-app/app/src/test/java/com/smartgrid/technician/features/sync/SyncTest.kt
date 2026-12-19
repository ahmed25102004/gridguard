package com.smartgrid.technician.features.sync

import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.fakes.FakeApiService
import com.smartgrid.technician.fakes.FakeConnectivityObserver
import com.smartgrid.technician.fakes.FakeLocalDb
import com.smartgrid.technician.fakes.FakeMutationQueue
import com.smartgrid.technician.fakes.FakeWorkOrderDao
import com.smartgrid.technician.features.assets.data.AssetRepositoryImpl
import com.smartgrid.technician.features.assets.data.BaselineAssets
import com.smartgrid.technician.features.scanner.ui.QrScannerViewModel
import com.smartgrid.technician.features.sync.data.ConflictResolution
import com.smartgrid.technician.features.sync.data.DeltaPullResponse
import com.smartgrid.technician.features.sync.data.MutationSyncStatus
import com.smartgrid.technician.features.sync.data.SyncMutation
import com.smartgrid.technician.features.sync.data.SyncPushResult
import com.smartgrid.technician.features.sync.data.SyncRemoteDataSource
import com.smartgrid.technician.features.sync.data.SyncRunResult
import com.smartgrid.technician.features.sync.data.SyncServiceImpl
import com.smartgrid.technician.features.sync.data.SyncStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SyncTest {

    private val testDispatcher = StandardTestDispatcher()
    private lateinit var fakeQueue: FakeMutationQueue
    private lateinit var fakeWorkOrderDao: FakeWorkOrderDao
    private lateinit var fakeConnectivity: FakeConnectivityObserver
    private lateinit var fakeRemote: FakeSyncRemoteDataSource

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        fakeQueue = FakeMutationQueue()
        fakeWorkOrderDao = FakeWorkOrderDao()
        fakeConnectivity = FakeConnectivityObserver(ConnectivityObserver.Status.UNAVAILABLE)
        fakeRemote = FakeSyncRemoteDataSource()
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun createService(scope: CoroutineScope = CoroutineScope(SupervisorJob() + testDispatcher)): SyncServiceImpl {
        return SyncServiceImpl(
            mutationQueue = fakeQueue,
            workOrderDao = fakeWorkOrderDao,
            remoteDataSource = fakeRemote,
            connectivityObserver = fakeConnectivity,
            serviceScope = scope,
            ioDispatcher = testDispatcher
        )
    }

    @Test
    fun `offline mutations persist across service restart and prevent duplicates`() = runTest(testDispatcher) {
        val service1 = createService()
        assertTrue(service1.enqueueWorkOrderEdit("WO-1", "{\"status\":\"IN_PROGRESS\"}", 100L, id = "mut-1"))
        assertTrue(service1.enqueueInspectionRecord("INSP-1", "{\"notes\":\"OK\"}", 101L, id = "mut-2"))
        assertTrue(service1.enqueueTimeLog("WO-1", "{\"hours\":2.0}", 102L, id = "mut-3"))

        // Duplicate ID must be rejected
        assertFalse(service1.enqueueWorkOrderEdit("WO-1", "{\"status\":\"COMPLETED\"}", 103L, id = "mut-1"))

        assertEquals(SyncStatus.PENDING_CHANGES, service1.syncState.value.status)
        assertEquals(3, service1.syncState.value.pendingCount)

        // Simulate app restart with new SyncServiceImpl reading same persistent queue
        val service2 = createService()
        assertEquals(SyncStatus.PENDING_CHANGES, service2.syncState.value.status)
        assertEquals(3, service2.syncState.value.pendingCount)
    }

    @Test
    fun `automatic synchronization triggers when connectivity returns`() = runTest(testDispatcher) {
        val scope = CoroutineScope(SupervisorJob() + testDispatcher)
        val service = createService(scope)
        service.startMonitoring()
        advanceUntilIdle()

        service.enqueueWorkOrderEdit("WO-1", "{\"status\":\"ACKNOWLEDGED\"}", 100L, id = "mut-auto-1")
        assertEquals(1, service.syncState.value.pendingCount)

        // Reconnect network
        fakeConnectivity.setStatus(ConnectivityObserver.Status.AVAILABLE)
        advanceUntilIdle()

        assertEquals(SyncStatus.SYNCED, service.syncState.value.status)
        assertEquals(0, service.syncState.value.pendingCount)
        assertEquals(listOf("mut-auto-1"), fakeRemote.pushedIds)
        service.stopMonitoring()
    }

    @Test
    fun `failed synchronization retains payload, increments retryCount, and succeeds on manual retry`() =
        runTest(testDispatcher) {
            fakeConnectivity.setStatus(ConnectivityObserver.Status.AVAILABLE)
            fakeRemote.nextPushBehavior = {
                SyncPushResult.TransientError("503 Service Unavailable")
            }

            val service = createService()
            service.enqueueInspectionRecord("INSP-9", "{\"temp\":72}", 200L, id = "mut-retry")

            val firstRun = service.syncNow() as SyncRunResult.Completed
            assertEquals(0, firstRun.syncedCount)
            assertEquals(1, firstRun.failedCount)

            val failedItem = fakeQueue.getAllMutations().first()
            assertEquals(MutationSyncStatus.FAILED, failedItem.syncStatus)
            assertEquals(1, failedItem.retryCount)
            assertEquals(1, service.syncState.value.pendingCount)

            // Now server recovers; manual Sync Now succeeds
            fakeRemote.nextPushBehavior = { SyncPushResult.Success(300L) }
            val secondRun = service.syncNow() as SyncRunResult.Completed
            assertEquals(1, secondRun.syncedCount)
            assertEquals(0, secondRun.failedCount)
            assertEquals(SyncStatus.SYNCED, service.syncState.value.status)
        }

    @Test
    fun `conflict detection preserves local and server data and supports resolution`() =
        runTest(testDispatcher) {
            fakeConnectivity.setStatus(ConnectivityObserver.Status.AVAILABLE)
            fakeRemote.nextPushBehavior = {
                SyncPushResult.Conflict(
                    serverVersion = 999L,
                    serverPayloadJson = "{\"status\":\"COMPLETED\",\"updated_by\":\"dispatch\"}",
                    message = "Server record modified at version 999"
                )
            }

            val service = createService()
            service.enqueueWorkOrderEdit("WO-55", "{\"status\":\"IN_PROGRESS\"}", 500L, id = "mut-conflict")

            val runResult = service.syncNow() as SyncRunResult.Completed
            assertEquals(1, runResult.conflictCount)
            assertEquals(SyncStatus.CONFLICT, service.syncState.value.status)
            assertEquals(1, service.syncState.value.conflicts.size)

            val conflict = service.syncState.value.conflicts.first()
            assertEquals("{\"status\":\"IN_PROGRESS\"}", conflict.localPayloadJson)
            assertEquals("{\"status\":\"COMPLETED\",\"updated_by\":\"dispatch\"}", conflict.serverPayloadJson)

            // Resolve by accepting server state
            service.resolveConflict("mut-conflict", ConflictResolution.ACCEPT_SERVER)
            assertEquals(SyncStatus.SYNCED, service.syncState.value.status)
            assertTrue(service.syncState.value.conflicts.isEmpty())
        }

    @Test
    fun `simulated network disconnection mid-sync preserves remaining pending mutations`() =
        runTest(testDispatcher) {
            fakeConnectivity.setStatus(ConnectivityObserver.Status.AVAILABLE)
            val service = createService()
            service.enqueueWorkOrderEdit("WO-1", "{}", 1L, id = "m1")
            service.enqueueWorkOrderEdit("WO-2", "{}", 2L, id = "m2")

            fakeRemote.nextPushBehavior = { mutation ->
                if (mutation.id == "m1") {
                    // Simulate dropping connection right after first mutation
                    fakeConnectivity.setStatus(ConnectivityObserver.Status.LOST)
                    SyncPushResult.Success(10L)
                } else {
                    SyncPushResult.Success(11L)
                }
            }

            val res = service.syncNow() as SyncRunResult.Completed
            assertEquals(1, res.syncedCount)
            assertEquals(1, service.syncState.value.pendingCount)
            assertEquals("m2", fakeQueue.getPendingAndRetryable().single().id)
        }

    @Test
    fun `QrScannerViewModel resolves cached asset by serial or URI and handles unknown QR gracefully`() =
        runTest(testDispatcher) {
            val localDb = FakeLocalDb().apply { initialize(ByteArray(32)) }
            val assetRepo = AssetRepositoryImpl(
                apiService = FakeApiService(),
                localDb = localDb,
                connectivityObserver = fakeConnectivity,
                ioDispatcher = testDispatcher
            )
            assetRepo.seedInitialAssetsIfEmpty(BaselineAssets.initialList)

            val scannerVm = QrScannerViewModel(assetRepo)
            val knownSerial = BaselineAssets.initialList.first().serialNumber

            scannerVm.onQrCodeDetected("smartgrid://asset/$knownSerial")
            advanceUntilIdle()

            assertFalse(scannerVm.uiState.value.isLookingUp)
            assertNotNull(scannerVm.uiState.value.matchedAsset)
            assertEquals(knownSerial, scannerVm.uiState.value.matchedAsset?.serialNumber)

            // Reset and scan unknown QR tag
            scannerVm.resetScan()
            scannerVm.onQrCodeDetected("UNKNOWN-TAG-9999")
            advanceUntilIdle()

            assertNull(scannerVm.uiState.value.matchedAsset)
            assertNotNull(scannerVm.uiState.value.errorMessage)
        }

    private class FakeSyncRemoteDataSource : SyncRemoteDataSource {
        val pushedIds = mutableListOf<String>()
        var nextPushBehavior: (SyncMutation) -> SyncPushResult = {
            SyncPushResult.Success(System.currentTimeMillis())
        }

        override fun isConfigured(): Boolean = true

        override suspend fun pushMutationDelta(mutation: SyncMutation): SyncPushResult {
            pushedIds.add(mutation.id)
            return nextPushBehavior(mutation)
        }

        override suspend fun pullDeltaUpdates(sinceTimestamp: Long): Result<DeltaPullResponse> {
            return Result.success(DeltaPullResponse(System.currentTimeMillis(), 0))
        }
    }
}
