package com.smartgrid.technician.features.alerts

import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.fakes.FakeAlertDao
import com.smartgrid.technician.fakes.FakeChatHistoryDao
import com.smartgrid.technician.fakes.FakeConnectivityObserver
import com.smartgrid.technician.fakes.FakeWorkOrderDao
import com.smartgrid.technician.features.alerts.data.AlertPriority
import com.smartgrid.technician.features.alerts.data.AlertRepositoryImpl
import com.smartgrid.technician.features.alerts.data.AlertStatus
import com.smartgrid.technician.features.alerts.data.BaselineAlerts
import com.smartgrid.technician.features.alerts.data.ConfigurableAlertService
import com.smartgrid.technician.features.alerts.ui.AlertViewModel
import com.smartgrid.technician.features.assistant.data.BaselineManualExcerpts
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.workorders.data.WorkOrderRepositoryImpl
import com.smartgrid.technician.features.workorders.ui.WorkOrderViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
class AlertAndWorkOrderTest {

    private val testDispatcher = StandardTestDispatcher()
    private lateinit var fakeAlertDao: FakeAlertDao
    private lateinit var fakeChatDao: FakeChatHistoryDao
    private lateinit var fakeWorkOrderDao: FakeWorkOrderDao
    private lateinit var fakeConnectivity: FakeConnectivityObserver
    private lateinit var alertRepository: AlertRepositoryImpl
    private lateinit var workOrderRepository: WorkOrderRepositoryImpl

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        fakeAlertDao = FakeAlertDao()
        fakeChatDao = FakeChatHistoryDao()
        fakeWorkOrderDao = FakeWorkOrderDao()
        fakeConnectivity = FakeConnectivityObserver(ConnectivityObserver.Status.UNAVAILABLE)
        alertRepository = AlertRepositoryImpl(
            alertDao = fakeAlertDao,
            chatHistoryDao = fakeChatDao,
            alertService = ConfigurableAlertService(),
            ioDispatcher = testDispatcher
        )
        workOrderRepository = WorkOrderRepositoryImpl(
            workOrderDao = fakeWorkOrderDao,
            alertRepository = alertRepository,
            ioDispatcher = testDispatcher
        )
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun `alert persistence prevents duplicates and prioritizes Emergency over Routine`() =
        runTest(testDispatcher) {
            alertRepository.seedInitialAlertsIfEmpty(BaselineAlerts.initialList)
            val duplicate = BaselineAlerts.initialList.first()

            val insertedAgain = alertRepository.ingestAlert(duplicate)
            assertFalse(insertedAgain)
            assertEquals(2, fakeAlertDao.getAlertCount())

            val loaded = alertRepository.loadAlerts().getOrThrow()
            assertEquals(AlertPriority.EMERGENCY, loaded.first().priority)
            assertEquals(AlertPriority.ROUTINE, loaded.last().priority)
        }

    @Test
    fun `offline cached manual lookup returns excerpt for alert and handles missing manual gracefully`() =
        runTest(testDispatcher) {
            fakeChatDao.upsertManualExcerpts(BaselineManualExcerpts.initialList)
            alertRepository.seedInitialAlertsIfEmpty(BaselineAlerts.initialList)

            val emergencyAlert = BaselineAlerts.initialList.first()
            val excerpt = alertRepository.getCachedManualForAlert(emergencyAlert)
            assertNotNull(excerpt)
            assertEquals("OEM Power Transformer Manual", excerpt!!.sourceTitle)
            assertEquals(12, excerpt.pageNumber)

            val unmappedAlert = emergencyAlert.copy(
                alertId = "ALT-MISSING",
                anomalyType = "Unmapped Exotic Telemetry XYZ",
                assetName = "Unmapped Equipment",
                manualSourceTitle = "Nonexistent Manual",
                manualPageNumber = 999
            )
            val missingExcerpt = alertRepository.getCachedManualForAlert(unmappedAlert)
            assertNull(missingExcerpt)
        }

    @Test
    fun `AlertViewModel opens details with cached manual offline`() =
        runTest(testDispatcher) {
            fakeChatDao.upsertManualExcerpts(BaselineManualExcerpts.initialList)
            alertRepository.seedInitialAlertsIfEmpty(BaselineAlerts.initialList)

            val vm = AlertViewModel(alertRepository, fakeConnectivity)
            advanceUntilIdle()

            assertTrue(vm.uiState.value.isOffline)
            assertEquals(AlertPriority.EMERGENCY, vm.uiState.value.primaryBannerAlert?.priority)

            vm.openAlertDetails("ALT-2026-001")
            advanceUntilIdle()

            assertNotNull(vm.uiState.value.selectedAlert)
            assertNotNull(vm.uiState.value.cachedManualExcerpt)
            assertEquals(12, vm.uiState.value.cachedManualExcerpt?.pageNumber)
        }

    @Test
    fun `QuickWorkOrder pre-fills fields, validates input, persists, and prevents duplicates`() =
        runTest(testDispatcher) {
            alertRepository.seedInitialAlertsIfEmpty(BaselineAlerts.initialList)
            val alert = BaselineAlerts.initialList.first()

            val woVm = WorkOrderViewModel(workOrderRepository)
            woVm.openForAlert(alert)

            val prefilled = woVm.uiState.value
            assertTrue(prefilled.isVisible)
            assertEquals(alert.assetId, prefilled.assetId)
            assertEquals(WorkOrderPriority.EMERGENCY, prefilled.priority)
            assertTrue(prefilled.repairNotes.contains("Verify OTI/WTI"))

            // Validation rejects empty assetId
            woVm.onAssetIdChanged("  ")
            woVm.submit("tech_1")
            assertNotNull(woVm.uiState.value.validationError)

            // Restore and submit valid Work Order
            woVm.onAssetIdChanged(alert.assetId)
            woVm.submit("tech_1")
            advanceUntilIdle()

            val createdId = woVm.uiState.value.createdWorkOrderId
            assertNotNull(createdId)
            assertNotNull(fakeWorkOrderDao.getWorkOrderById(createdId!!))

            val updatedAlert = alertRepository.getAlertById(alert.alertId)
            assertEquals(createdId, updatedAlert?.linkedWorkOrderId)
            assertEquals(AlertStatus.WORK_ORDER_CREATED, updatedAlert?.status)

            // Duplicate creation for same alert is rejected
            val dupResult = workOrderRepository.createWorkOrderFromAlert(
                alertId = alert.alertId,
                assetId = alert.assetId,
                assetName = alert.assetName,
                substationLocation = alert.substationLocation,
                title = "Duplicate",
                repairNotes = "Duplicate notes",
                priority = WorkOrderPriority.EMERGENCY,
                technicianId = "tech_1"
            )
            assertTrue(dupResult.isFailure)
        }
}
