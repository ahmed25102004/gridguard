package com.smartgrid.technician.features.workorders.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.smartgrid.technician.ui.theme.ErrorRed
import com.smartgrid.technician.ui.theme.ErrorRedContainer
import com.smartgrid.technician.ui.theme.SuccessGreen
import com.smartgrid.technician.ui.theme.SuccessGreenContainer

object QuickWorkOrderTags {
    const val DIALOG = "quick_wo_dialog"
    const val ASSET_ID_FIELD = "quick_wo_asset_id"
    const val TITLE_FIELD = "quick_wo_title"
    const val PRIORITY_BADGE = "quick_wo_priority_badge"
    const val NOTES_FIELD = "quick_wo_notes"
    const val SUBMIT_BUTTON = "quick_wo_submit"
    const val CANCEL_BUTTON = "quick_wo_cancel"
    const val ERROR_BANNER = "quick_wo_error"
    const val SUCCESS_BANNER = "quick_wo_success"
}

@Composable
fun QuickWorkOrderDialog(
    viewModel: WorkOrderViewModel,
    technicianId: String,
    onWorkOrderCreated: (String) -> Unit = {}
) {
    val uiState by viewModel.uiState.collectAsStateWithLifecycle()
    if (!uiState.isVisible) return

    QuickWorkOrderDialogContent(
        uiState = uiState,
        onAssetIdChanged = { viewModel.onAssetIdChanged(it) },
        onTitleChanged = { viewModel.onTitleChanged(it) },
        onLocationChanged = { viewModel.onLocationChanged(it) },
        onRepairNotesChanged = { viewModel.onRepairNotesChanged(it) },
        onSubmit = { viewModel.submit(technicianId) },
        onDismiss = {
            uiState.createdWorkOrderId?.let(onWorkOrderCreated)
            viewModel.dismiss()
        }
    )
}

@Composable
fun QuickWorkOrderDialogContent(
    uiState: QuickWorkOrderUiState,
    onAssetIdChanged: (String) -> Unit,
    onTitleChanged: (String) -> Unit,
    onLocationChanged: (String) -> Unit,
    onRepairNotesChanged: (String) -> Unit,
    onSubmit: () -> Unit,
    onDismiss: () -> Unit
) {
    val isCreated = uiState.createdWorkOrderId != null

    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag(QuickWorkOrderTags.DIALOG),
        title = {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.Warning,
                    contentDescription = null,
                    tint = ErrorRed
                )
                Column {
                    Text(
                        text = "Quick-Create Work Order",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        text = "Linked to Alert ${uiState.originatingAlertId}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                // Priority Badge (Pre-filled Emergency)
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = ErrorRed,
                    modifier = Modifier.testTag(QuickWorkOrderTags.PRIORITY_BADGE)
                ) {
                    Text(
                        text = "PRIORITY: ${uiState.priority.displayName.uppercase()}",
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.Bold,
                        color = Color.White,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
                    )
                }

                // Success Banner
                uiState.createdWorkOrderId?.let { createdId ->
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = SuccessGreenContainer,
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag(QuickWorkOrderTags.SUCCESS_BANNER)
                    ) {
                        Row(
                            modifier = Modifier.padding(12.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(
                                imageVector = Icons.Default.CheckCircle,
                                contentDescription = null,
                                tint = SuccessGreen,
                                modifier = Modifier.size(18.dp)
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text(
                                text = "Work Order $createdId saved offline & queued for sync.",
                                style = MaterialTheme.typography.bodySmall,
                                fontWeight = FontWeight.Bold,
                                color = SuccessGreen
                            )
                        }
                    }
                }

                // Error / Validation Banner
                val errorText = uiState.validationError ?: uiState.errorMessage
                if (errorText != null) {
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = ErrorRedContainer,
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag(QuickWorkOrderTags.ERROR_BANNER)
                    ) {
                        Text(
                            text = errorText,
                            style = MaterialTheme.typography.bodySmall,
                            fontWeight = FontWeight.SemiBold,
                            color = ErrorRed,
                            modifier = Modifier.padding(10.dp)
                        )
                    }
                }

                OutlinedTextField(
                    value = uiState.assetId,
                    onValueChange = onAssetIdChanged,
                    label = { Text("Affected Asset ID *") },
                    singleLine = true,
                    enabled = !isCreated && !uiState.isSubmitting,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(QuickWorkOrderTags.ASSET_ID_FIELD)
                )

                OutlinedTextField(
                    value = uiState.title,
                    onValueChange = onTitleChanged,
                    label = { Text("Work Order Title *") },
                    singleLine = true,
                    enabled = !isCreated && !uiState.isSubmitting,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(QuickWorkOrderTags.TITLE_FIELD)
                )

                OutlinedTextField(
                    value = uiState.substationLocation,
                    onValueChange = onLocationChanged,
                    label = { Text("Substation Location") },
                    singleLine = true,
                    enabled = !isCreated && !uiState.isSubmitting,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier.fillMaxWidth()
                )

                OutlinedTextField(
                    value = uiState.repairNotes,
                    onValueChange = onRepairNotesChanged,
                    label = { Text("Recommended Repair Notes (AI) *") },
                    minLines = 3,
                    maxLines = 6,
                    enabled = !isCreated && !uiState.isSubmitting,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(QuickWorkOrderTags.NOTES_FIELD)
                )
            }
        },
        confirmButton = {
            if (isCreated) {
                Button(
                    onClick = onDismiss,
                    modifier = Modifier.testTag(QuickWorkOrderTags.CANCEL_BUTTON)
                ) {
                    Text("Done")
                }
            } else {
                Button(
                    onClick = onSubmit,
                    enabled = !uiState.isSubmitting && uiState.existingLinkedWorkOrderId == null,
                    colors = ButtonDefaults.buttonColors(containerColor = ErrorRed),
                    modifier = Modifier.testTag(QuickWorkOrderTags.SUBMIT_BUTTON)
                ) {
                    if (uiState.isSubmitting) {
                        CircularProgressIndicator(
                            strokeWidth = 2.dp,
                            color = Color.White,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                    }
                    Text(
                        text = "Create Emergency Work Order",
                        color = Color.White,
                        fontWeight = FontWeight.Bold
                    )
                }
            }
        },
        dismissButton = {
            if (!isCreated) {
                TextButton(
                    onClick = onDismiss,
                    modifier = Modifier.testTag(QuickWorkOrderTags.CANCEL_BUTTON)
                ) {
                    Text("Cancel")
                }
            }
        }
    )
}
