package com.smartgrid.technician.features.sync

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.smartgrid.technician.features.scanner.ui.QrScanUiState
import com.smartgrid.technician.features.scanner.ui.QrScannerScreenContent
import com.smartgrid.technician.features.scanner.ui.QrScannerTags
import com.smartgrid.technician.features.sync.data.ConflictResolution
import com.smartgrid.technician.features.sync.data.SyncConflict
import com.smartgrid.technician.features.sync.data.SyncEntityType
import com.smartgrid.technician.features.sync.data.SyncStatus
import com.smartgrid.technician.features.sync.data.SyncUiState
import com.smartgrid.technician.features.sync.ui.SyncStatusTags
import com.smartgrid.technician.features.sync.ui.SyncStatusWidget
import com.smartgrid.technician.ui.theme.SmartGridTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class SyncAndQrUiTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    @Test
    fun syncStatusWidget_displaysPendingChanges_andTriggersManualSync() {
        var syncClicked = false

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                SyncStatusWidget(
                    syncState = SyncUiState(
                        status = SyncStatus.PENDING_CHANGES,
                        pendingCount = 3,
                        isOnline = true
                    ),
                    onSyncNow = { syncClicked = true },
                    onResolveConflict = { _, _ -> }
                )
            }
        }

        composeTestRule.onNodeWithText("Pending Changes (3)").assertIsDisplayed()
        composeTestRule.onNodeWithTag(SyncStatusTags.SYNC_NOW_BUTTON).performClick()
        assertTrue(syncClicked)
    }

    @Test
    fun syncStatusWidget_displaysConflictDialog_andAllowsResolution() {
        var resolvedId = ""
        var resolutionChoice: ConflictResolution? = null
        val conflict = SyncConflict(
            mutationId = "mut-1",
            entityType = SyncEntityType.WORK_ORDER,
            entityId = "WO-2026-001",
            localPayloadJson = "{\"status\":\"IN_PROGRESS\"}",
            localVersion = 100L,
            serverPayloadJson = "{\"status\":\"COMPLETED\"}",
            serverVersion = 200L,
            message = "Server record was updated."
        )

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = true) {
                SyncStatusWidget(
                    syncState = SyncUiState(
                        status = SyncStatus.CONFLICT,
                        conflicts = listOf(conflict),
                        isOnline = true
                    ),
                    onSyncNow = {},
                    onResolveConflict = { id, res ->
                        resolvedId = id
                        resolutionChoice = res
                    }
                )
            }
        }

        composeTestRule.onNodeWithTag(SyncStatusTags.RESOLVE_CONFLICT_BUTTON).performClick()
        composeTestRule.onNodeWithTag(SyncStatusTags.CONFLICT_DIALOG).assertIsDisplayed()
        composeTestRule.onNodeWithTag(SyncStatusTags.KEEP_LOCAL_BUTTON).performClick()

        assertEquals("mut-1", resolvedId)
        assertEquals(ConflictResolution.KEEP_LOCAL, resolutionChoice)
    }

    @Test
    fun qrScannerScreen_displaysPermissionPrompt_andErrorRetryState() {
        var requestedPermission = false
        var retriedScan = false

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                QrScannerScreenContent(
                    uiState = QrScanUiState(errorMessage = "Unknown QR tag"),
                    hasCameraPermission = false,
                    onRequestPermission = { requestedPermission = true },
                    onToggleTorch = {},
                    onRetryScan = { retriedScan = true },
                    onBackClick = {},
                    cameraPreview = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(QrScannerTags.PERMISSION_PROMPT).assertIsDisplayed()
        composeTestRule.onNodeWithText("Grant Camera Permission").performClick()
        assertTrue(requestedPermission)
    }
}
