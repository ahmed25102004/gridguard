package com.smartgrid.technician.features.tasks

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import com.smartgrid.technician.features.tasks.data.BaselineWorkOrders
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus
import com.smartgrid.technician.features.tasks.ui.TaskDetailScreenContent
import com.smartgrid.technician.features.tasks.ui.TaskDetailTags
import com.smartgrid.technician.features.tasks.ui.TaskDetailUiState
import com.smartgrid.technician.features.tasks.ui.TaskListScreenContent
import com.smartgrid.technician.features.tasks.ui.TaskListUiState
import com.smartgrid.technician.features.tasks.ui.TaskScreenTags
import com.smartgrid.technician.features.tasks.ui.WorkLogFormContent
import com.smartgrid.technician.features.tasks.ui.WorkLogFormTags
import com.smartgrid.technician.ui.theme.SmartGridTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class TaskScreenTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    @Test
    fun taskListScreen_displaysPriorityCategories_andFiltersByPriority() {
        var selectedPriority: WorkOrderPriority? = null

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                TaskListScreenContent(
                    uiState = TaskListUiState(
                        workOrders = BaselineWorkOrders.initialList,
                        selectedPriority = null,
                        isOffline = true
                    ),
                    onPrioritySelected = { selectedPriority = it },
                    onRefresh = {},
                    onWorkOrderClick = {},
                    onBackClick = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(TaskScreenTags.priorityHeaderTag(WorkOrderPriority.EMERGENCY))
            .assertIsDisplayed()
        composeTestRule.onNodeWithTag(TaskScreenTags.workOrderCardTag("WO-2026-001"))
            .assertIsDisplayed()

        composeTestRule.onNodeWithTag(TaskScreenTags.priorityFilterTag(WorkOrderPriority.HIGH))
            .performClick()
        assertEquals(WorkOrderPriority.HIGH, selectedPriority)
    }

    @Test
    fun taskDetailScreen_displaysSpecsAndTriggersConfirmationDialog() {
        val sampleOrder = BaselineWorkOrders.initialList.first()
        var requestedStatus: WorkOrderStatus? = null
        var confirmed = false

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = true) {
                TaskDetailScreenContent(
                    uiState = TaskDetailUiState(
                        workOrder = sampleOrder,
                        pendingConfirmationStatus = WorkOrderStatus.ACKNOWLEDGED,
                        isOffline = true
                    ),
                    onRequestTransition = { requestedStatus = it },
                    onConfirmTransition = { confirmed = true },
                    onDismissTransition = {},
                    onOpenWorkLog = {},
                    onBackClick = {}
                )
            }
        }

        composeTestRule.onNodeWithText("25000 kVA").assertIsDisplayed()
        composeTestRule.onNodeWithText("132 kV / 33 kV").assertIsDisplayed()
        composeTestRule.onNodeWithText("North Cairo Substation — Bay 1").assertIsDisplayed()
        composeTestRule.onNodeWithText("2026-12-01").assertIsDisplayed()

        composeTestRule.onNodeWithTag(TaskDetailTags.CONFIRM_DIALOG).assertIsDisplayed()
        composeTestRule.onNodeWithTag(TaskDetailTags.CONFIRM_DIALOG_OK).performClick()
        assertEquals(true, confirmed)

        composeTestRule.onNodeWithTag(TaskDetailTags.TRANSITION_BUTTON).performClick()
        assertEquals(WorkOrderStatus.ACKNOWLEDGED, requestedStatus)
    }

    @Test
    fun workLogForm_submitsEnteredLaborHoursActionsAndComponents() {
        var submittedHours = ""
        var submittedActions = ""
        var submittedComponents = ""

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                WorkLogFormContent(
                    workOrderId = "WO-2026-001",
                    workOrderTitle = "Main Power Transformer Oil Temp Alarm",
                    isSaving = false,
                    errorMessage = null,
                    onSubmit = { hours, actions, components ->
                        submittedHours = hours
                        submittedActions = actions
                        submittedComponents = components
                    },
                    onBackClick = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(WorkLogFormTags.LABOR_HOURS_FIELD).performTextInput("3.5")
        composeTestRule.onNodeWithTag(WorkLogFormTags.REPAIR_ACTIONS_FIELD)
            .performTextInput("Replaced faulty cooling fan relay")
        composeTestRule.onNodeWithTag(WorkLogFormTags.REPLACED_COMPONENTS_FIELD)
            .performTextInput("Fan Relay K2")
        composeTestRule.onNodeWithTag(WorkLogFormTags.SUBMIT_BUTTON).performClick()

        assertEquals("3.5", submittedHours)
        assertEquals("Replaced faulty cooling fan relay", submittedActions)
        assertEquals("Fan Relay K2", submittedComponents)
    }
}
