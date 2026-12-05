package com.smartgrid.technician.features.tasks

import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.fakes.FakeConnectivityObserver
import com.smartgrid.technician.fakes.FakeWorkOrderDao
import com.smartgrid.technician.features.tasks.data.BaselineWorkOrders
import com.smartgrid.technician.features.tasks.data.TaskRepositoryImpl
import com.smartgrid.technician.features.tasks.domain.MutationType
import com.smartgrid.technician.features.tasks.domain.QueuedMutation
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus
import com.smartgrid.technician.features.tasks.ui.TaskDetailViewModel
import com.smartgrid.technician.features.tasks.ui.TaskListViewModel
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
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.util.UUID

@OptIn(ExperimentalCoroutinesApi::class)
class TaskRepositoryAndViewModelTest {

    private val testDispatcher = StandardTestDispatcher()
    private lateinit var fakeDao: FakeWorkOrderDao
    private lateinit var fakeConnectivity: FakeConnectivityObserver
    private lateinit var repository: TaskRepositoryImpl

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        fakeDao = FakeWorkOrderDao()
        fakeConnectivity = FakeConnectivityObserver(ConnectivityObserver.Status.UNAVAILABLE)
        repository = TaskRepositoryImpl(
            workOrderDao = fakeDao,
            ioDispatcher = testDispatcher
        )
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun `valid sequential transitions Acknowledge to In Progress to Completed succeed and queue UUID mutations`() =
        runTest(testDispatcher) {
            repository.seedInitialWorkOrdersIfEmpty(BaselineWorkOrders.initialList)
            val id = "WO-2026-001" // Starts ASSIGNED

            val step1 = repository.transitionWorkOrderStatus(id, WorkOrderStatus.ACKNOWLEDGED)
            assertTrue(step1.isSuccess)
            assertEquals(WorkOrderStatus.ACKNOWLEDGED, step1.getOrThrow().status)

            val step2 = repository.transitionWorkOrderStatus(id, WorkOrderStatus.IN_PROGRESS)
            assertTrue(step2.isSuccess)
            assertEquals(WorkOrderStatus.IN_PROGRESS, step2.getOrThrow().status)

            val step3 = repository.transitionWorkOrderStatus(id, WorkOrderStatus.COMPLETED)
            assertTrue(step3.isSuccess)
            assertEquals(WorkOrderStatus.COMPLETED, step3.getOrThrow().status)

            val mutations = repository.getPendingMutations(id)
            assertEquals(3, mutations.size)
            val keys = mutations.map { it.idempotencyKey }
            assertEquals(3, keys.distinct().size)
            keys.forEach { key ->
                // Validates proper UUID format
                assertNotNull(UUID.fromString(key))
            }
            assertEquals(
                listOf(
                    WorkOrderStatus.ACKNOWLEDGED,
                    WorkOrderStatus.IN_PROGRESS,
                    WorkOrderStatus.COMPLETED
                ),
                mutations.map { it.targetStatus }
            )
        }

    @Test
    fun `invalid status transitions are rejected without modifying local storage`() =
        runTest(testDispatcher) {
            repository.seedInitialWorkOrdersIfEmpty(BaselineWorkOrders.initialList)
            val id = "WO-2026-001" // Starts ASSIGNED

            // Skipping straight to IN_PROGRESS or COMPLETED must fail
            val skipToInProgress = repository.transitionWorkOrderStatus(id, WorkOrderStatus.IN_PROGRESS)
            assertTrue(skipToInProgress.isFailure)

            val skipToCompleted = repository.transitionWorkOrderStatus(id, WorkOrderStatus.COMPLETED)
            assertTrue(skipToCompleted.isFailure)

            // Transitioning backward from ACKNOWLEDGED -> ASSIGNED must fail
            repository.transitionWorkOrderStatus(id, WorkOrderStatus.ACKNOWLEDGED)
            val backward = repository.transitionWorkOrderStatus(id, WorkOrderStatus.ASSIGNED)
            assertTrue(backward.isFailure)

            // Verify only the 1 valid transition was persisted and queued
            val persisted = repository.getWorkOrderById(id).getOrThrow()
            assertEquals(WorkOrderStatus.ACKNOWLEDGED, persisted.status)
            assertEquals(1, repository.getPendingMutations(id).size)
        }

    @Test
    fun `duplicate idempotency key is rejected by mutation queue`() {
        val duplicateKey = UUID.randomUUID().toString()
        val first = QueuedMutation(
            idempotencyKey = duplicateKey,
            workOrderId = "WO-2026-001",
            mutationType = MutationType.STATUS_TRANSITION,
            targetStatus = WorkOrderStatus.ACKNOWLEDGED,
            payloadJson = "{}"
        )
        assertTrue(fakeDao.enqueueMutation(first))
        assertFalse(fakeDao.enqueueMutation(first.copy(payloadJson = "{\"retry\":true}")))
        assertEquals(1, fakeDao.getPendingMutations("WO-2026-001").size)
    }

    @Test
    fun `saveWorkLog validates input and persists locally offline`() = runTest(testDispatcher) {
        repository.seedInitialWorkOrdersIfEmpty(BaselineWorkOrders.initialList)
        val id = "WO-2026-002"

        val invalidHours = repository.saveWorkLog(id, "tech_1", 0.0, "Checked SF6", "None")
        assertTrue(invalidHours.isFailure)

        val blankActions = repository.saveWorkLog(id, "tech_1", 1.5, "   ", "None")
        assertTrue(blankActions.isFailure)

        val valid = repository.saveWorkLog(
            workOrderId = id,
            technicianId = "tech_1",
            laborHours = 2.5,
            repairActions = "Topped up SF6 gas and replaced pressure gauge seal",
            replacedComponents = "Pressure Gauge Seal"
        )
        assertTrue(valid.isSuccess)

        val logs = repository.getWorkLogsForOrder(id).getOrThrow()
        assertEquals(1, logs.size)
        assertEquals(2.5, logs.first().laborHours, 0.001)
        assertEquals("Pressure Gauge Seal", logs.first().replacedComponents)

        val mutations = repository.getPendingMutations(id)
        assertEquals(1, mutations.size)
        assertEquals(MutationType.WORK_LOG_CREATE, mutations.first().mutationType)
        assertNotEquals("", mutations.first().idempotencyKey)
    }

    @Test
    fun `TaskListViewModel categorizes and filters work orders by priority offline`() =
        runTest(testDispatcher) {
            repository.seedInitialWorkOrdersIfEmpty(BaselineWorkOrders.initialList)
            val viewModel = TaskListViewModel(repository, fakeConnectivity)
            advanceUntilIdle()

            val state = viewModel.uiState.value
            assertTrue(state.isOffline)
            assertEquals(4, state.workOrders.size)
            assertEquals(
                listOf(
                    WorkOrderPriority.EMERGENCY,
                    WorkOrderPriority.HIGH,
                    WorkOrderPriority.MEDIUM,
                    WorkOrderPriority.LOW
                ),
                state.groupedByPriority.keys.toList()
            )

            viewModel.selectPriority(WorkOrderPriority.EMERGENCY)
            assertEquals(1, viewModel.uiState.value.groupedByPriority.size)
            assertEquals(1, viewModel.uiState.value.groupedByPriority[WorkOrderPriority.EMERGENCY]?.size)
        }

    @Test
    fun `TaskDetailViewModel requires confirmation before applying status transition`() =
        runTest(testDispatcher) {
            repository.seedInitialWorkOrdersIfEmpty(BaselineWorkOrders.initialList)
            val viewModel = TaskDetailViewModel(repository, fakeConnectivity)
            viewModel.loadWorkOrder("WO-2026-001")
            advanceUntilIdle()

            assertEquals(WorkOrderStatus.ASSIGNED, viewModel.uiState.value.workOrder?.status)

            // Requesting transition opens confirmation state without mutating yet
            viewModel.requestStatusTransition(WorkOrderStatus.ACKNOWLEDGED)
            assertEquals(WorkOrderStatus.ACKNOWLEDGED, viewModel.uiState.value.pendingConfirmationStatus)
            assertEquals(WorkOrderStatus.ASSIGNED, viewModel.uiState.value.workOrder?.status)

            // Dismissing cancels transition
            viewModel.dismissStatusConfirmation()
            assertNull(viewModel.uiState.value.pendingConfirmationStatus)
            assertEquals(WorkOrderStatus.ASSIGNED, viewModel.uiState.value.workOrder?.status)

            // Confirming applies and persists transition
            viewModel.requestStatusTransition(WorkOrderStatus.ACKNOWLEDGED)
            viewModel.confirmStatusTransition()
            advanceUntilIdle()

            assertNull(viewModel.uiState.value.pendingConfirmationStatus)
            assertEquals(WorkOrderStatus.ACKNOWLEDGED, viewModel.uiState.value.workOrder?.status)
            assertEquals(1, viewModel.uiState.value.pendingMutations.size)
        }
}
