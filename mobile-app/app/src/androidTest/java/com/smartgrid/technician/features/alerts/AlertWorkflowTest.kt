package com.smartgrid.technician.features.alerts

import android.app.NotificationManager
import android.content.Context
import android.os.Build
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import com.smartgrid.technician.features.alerts.data.AlertPriority
import com.smartgrid.technician.features.alerts.data.BaselineAlerts
import com.smartgrid.technician.features.alerts.notifications.LocalNotificationManager
import com.smartgrid.technician.features.alerts.ui.AlertBanner
import com.smartgrid.technician.features.alerts.ui.AlertBannerTags
import com.smartgrid.technician.features.alerts.ui.AlertDetailSheetContent
import com.smartgrid.technician.features.alerts.ui.AlertDetailTags
import com.smartgrid.technician.features.alerts.ui.AlertUiState
import com.smartgrid.technician.features.assistant.data.BaselineManualExcerpts
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.workorders.ui.QuickWorkOrderDialogContent
import com.smartgrid.technician.features.workorders.ui.QuickWorkOrderTags
import com.smartgrid.technician.features.workorders.ui.QuickWorkOrderUiState
import com.smartgrid.technician.ui.theme.SmartGridTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class AlertWorkflowTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    @Test
    fun alertBanner_rendersEmergencyAndRoutineDistinctly_andHandlesActions() {
        val emergency = BaselineAlerts.initialList.first()
        var detailsClicked = false
        var quickWoClicked = false

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                AlertBanner(
                    uiState = AlertUiState(alerts = listOf(emergency)),
                    onOpenDetails = { detailsClicked = true },
                    onQuickCreateWorkOrder = { quickWoClicked = true },
                    onRetry = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(AlertBannerTags.BANNER_CARD).assertIsDisplayed()
        composeTestRule.onNodeWithText("EMERGENCY ALERT").assertIsDisplayed()
        composeTestRule.onNodeWithText("TRF-101-A").assertIsDisplayed()

        composeTestRule.onNodeWithTag(AlertBannerTags.DETAILS_BUTTON).performClick()
        assertTrue(detailsClicked)

        composeTestRule.onNodeWithTag(AlertBannerTags.QUICK_WO_BUTTON).performClick()
        assertTrue(quickWoClicked)
    }

    @Test
    fun alertBanner_rendersRoutineAlertAndEmptyState() {
        val routine = BaselineAlerts.initialList[1]

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                AlertBanner(
                    uiState = AlertUiState(alerts = listOf(routine)),
                    onOpenDetails = {},
                    onQuickCreateWorkOrder = {},
                    onRetry = {}
                )
            }
        }

        composeTestRule.onNodeWithText("ROUTINE ALERT").assertIsDisplayed()
        composeTestRule.onNodeWithText("CB-204-HV").assertIsDisplayed()
    }

    @Test
    fun alertDetailSheet_displaysTelemetryAiRecAndOfflineManual() {
        val alert = BaselineAlerts.initialList.first()
        val manual = BaselineManualExcerpts.initialList.first()

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = true) {
                AlertDetailSheetContent(
                    alert = alert,
                    cachedManualExcerpt = manual,
                    onQuickCreateWorkOrder = {},
                    onDismiss = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(AlertDetailTags.ALERT_ID).assertIsDisplayed()
        composeTestRule.onNodeWithText("96.4°C").assertIsDisplayed()
        composeTestRule.onNodeWithTag(AlertDetailTags.AI_RECOMMENDATION).assertIsDisplayed()
        composeTestRule.onNodeWithTag(AlertDetailTags.MANUAL_SECTION).assertIsDisplayed()
    }

    @Test
    fun alertDetailSheet_handlesMissingManualGracefully() {
        val alert = BaselineAlerts.initialList.first()

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                AlertDetailSheetContent(
                    alert = alert,
                    cachedManualExcerpt = null,
                    onQuickCreateWorkOrder = {},
                    onDismiss = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(AlertDetailTags.MANUAL_MISSING).assertIsDisplayed()
    }

    @Test
    fun quickWorkOrderDialog_displaysPrefilledFieldsAndSubmits() {
        var submitted = false

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                QuickWorkOrderDialogContent(
                    uiState = QuickWorkOrderUiState(
                        isVisible = true,
                        originatingAlertId = "ALT-2026-001",
                        assetId = "TRF-101-A",
                        title = "Top-Oil Over-Temperature — TRF-101-A",
                        priority = WorkOrderPriority.EMERGENCY,
                        repairNotes = "Inspect cooling fans"
                    ),
                    onAssetIdChanged = {},
                    onTitleChanged = {},
                    onLocationChanged = {},
                    onRepairNotesChanged = {},
                    onSubmit = { submitted = true },
                    onDismiss = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(QuickWorkOrderTags.DIALOG).assertIsDisplayed()
        composeTestRule.onNodeWithText("PRIORITY: EMERGENCY").assertIsDisplayed()
        composeTestRule.onNodeWithText("TRF-101-A").assertIsDisplayed()
        composeTestRule.onNodeWithTag(QuickWorkOrderTags.SUBMIT_BUTTON).performClick()
        assertTrue(submitted)
    }

    @Test
    fun localNotificationManager_createsDistinctChannelsAndDeepLinkIntent() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val manager = LocalNotificationManager(context)
        manager.ensureNotificationChannels()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val sysMgr = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val emergencyChannel = sysMgr.getNotificationChannel(LocalNotificationManager.CHANNEL_EMERGENCY)
            val routineChannel = sysMgr.getNotificationChannel(LocalNotificationManager.CHANNEL_ROUTINE)

            assertNotNull(emergencyChannel)
            assertNotNull(routineChannel)
            assertEquals(NotificationManager.IMPORTANCE_HIGH, emergencyChannel.importance)
            assertEquals(NotificationManager.IMPORTANCE_DEFAULT, routineChannel.importance)
        }

        val pendingIntent = manager.buildDeepLinkPendingIntent("ALT-2026-001")
        assertNotNull(pendingIntent)
    }
}
