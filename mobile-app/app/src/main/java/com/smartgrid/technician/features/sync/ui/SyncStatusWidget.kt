package com.smartgrid.technician.features.sync.ui

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.material.icons.filled.CloudDone
import androidx.compose.material.icons.filled.CloudOff
import androidx.compose.material.icons.filled.CloudSync
import androidx.compose.material.icons.filled.Sync
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.smartgrid.technician.features.sync.data.ConflictResolution
import com.smartgrid.technician.features.sync.data.SyncConflict
import com.smartgrid.technician.features.sync.data.SyncStatus
import com.smartgrid.technician.features.sync.data.SyncUiState
import com.smartgrid.technician.ui.theme.ElectricBlue
import com.smartgrid.technician.ui.theme.ElectricBlueContainer
import com.smartgrid.technician.ui.theme.ErrorRed
import com.smartgrid.technician.ui.theme.ErrorRedContainer
import com.smartgrid.technician.ui.theme.SuccessGreen
import com.smartgrid.technician.ui.theme.SuccessGreenContainer
import com.smartgrid.technician.ui.theme.WarningAmber
import com.smartgrid.technician.ui.theme.WarningAmberContainer
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

object SyncStatusTags {
    const val WIDGET_CARD = "sync_status_widget_card"
    const val STATUS_LABEL = "sync_status_label"
    const val SYNC_NOW_BUTTON = "sync_now_button"
    const val RESOLVE_CONFLICT_BUTTON = "sync_resolve_conflict_button"
    const val CONFLICT_DIALOG = "sync_conflict_dialog"
    const val KEEP_LOCAL_BUTTON = "sync_conflict_keep_local"
    const val ACCEPT_SERVER_BUTTON = "sync_conflict_accept_server"
}

/**
 * Displays real-time synchronization state (Synced, Syncing, Pending Changes, Conflict)
 * with a manual "Sync Now" trigger and Conflict Resolution dialog.
 */
@Composable
fun SyncStatusWidget(
    syncState: SyncUiState,
    onSyncNow: () -> Unit,
    onResolveConflict: (mutationId: String, resolution: ConflictResolution) -> Unit,
    modifier: Modifier = Modifier
) {
    var activeConflict by remember { mutableStateOf<SyncConflict?>(null) }

    val (bgColor, accentColor, icon) = when (syncState.status) {
        SyncStatus.SYNCED -> Triple(SuccessGreenContainer, SuccessGreen, Icons.Default.CloudDone)
        SyncStatus.SYNCING -> Triple(ElectricBlueContainer, ElectricBlue, Icons.Default.CloudSync)
        SyncStatus.PENDING_CHANGES -> Triple(WarningAmberContainer, WarningAmber, Icons.Default.CloudOff)
        SyncStatus.CONFLICT, SyncStatus.ERROR -> Triple(ErrorRedContainer, ErrorRed, Icons.Default.Warning)
    }

    Card(
        modifier = modifier
            .fillMaxWidth()
            .testTag(SyncStatusTags.WIDGET_CARD),
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = Color.White),
        border = BorderStroke(1.dp, accentColor.copy(alpha = 0.4f)),
        elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.weight(1f)
                ) {
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = bgColor
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            if (syncState.status == SyncStatus.SYNCING) {
                                CircularProgressIndicator(
                                    strokeWidth = 2.dp,
                                    color = accentColor,
                                    modifier = Modifier.size(15.dp)
                                )
                            } else {
                                Icon(
                                    imageVector = icon,
                                    contentDescription = null,
                                    tint = accentColor,
                                    modifier = Modifier.size(16.dp)
                                )
                            }
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = when (syncState.status) {
                                    SyncStatus.PENDING_CHANGES -> "${syncState.status.label} (${syncState.pendingCount})"
                                    else -> syncState.status.label
                                },
                                style = MaterialTheme.typography.labelMedium,
                                fontWeight = FontWeight.Bold,
                                color = accentColor,
                                modifier = Modifier.testTag(SyncStatusTags.STATUS_LABEL)
                            )
                        }
                    }

                    Spacer(modifier = Modifier.width(8.dp))

                    Text(
                        text = syncState.lastSyncedAt?.let {
                            "Last: ${formatSyncTime(it)}"
                        } ?: if (syncState.isOnline) "Online" else "Offline",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }

                Button(
                    onClick = onSyncNow,
                    enabled = syncState.status != SyncStatus.SYNCING,
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = ElectricBlue),
                    modifier = Modifier.testTag(SyncStatusTags.SYNC_NOW_BUTTON)
                ) {
                    Icon(
                        imageVector = Icons.Default.Sync,
                        contentDescription = null,
                        tint = Color.White,
                        modifier = Modifier.size(16.dp)
                    )
                    Spacer(modifier = Modifier.width(4.dp))
                    Text(
                        text = "Sync Now",
                        style = MaterialTheme.typography.labelMedium,
                        fontWeight = FontWeight.Bold,
                        color = Color.White
                    )
                }
            }

            if (syncState.conflicts.isNotEmpty()) {
                val firstConflict = syncState.conflicts.first()
                OutlinedButton(
                    onClick = { activeConflict = firstConflict },
                    shape = RoundedCornerShape(10.dp),
                    border = BorderStroke(1.dp, ErrorRed),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag(SyncStatusTags.RESOLVE_CONFLICT_BUTTON)
                ) {
                    Text(
                        text = "Resolve ${syncState.conflicts.size} Sync Conflict(s)",
                        color = ErrorRed,
                        fontWeight = FontWeight.Bold
                    )
                }
            }

            syncState.lastError?.takeIf { it.isNotBlank() }?.let { err ->
                Text(
                    text = err,
                    style = MaterialTheme.typography.bodySmall,
                    color = accentColor
                )
            }
        }
    }

    activeConflict?.let { conflict ->
        ConflictResolutionDialog(
            conflict = conflict,
            onKeepLocal = {
                onResolveConflict(conflict.mutationId, ConflictResolution.KEEP_LOCAL)
                activeConflict = null
            },
            onAcceptServer = {
                onResolveConflict(conflict.mutationId, ConflictResolution.ACCEPT_SERVER)
                activeConflict = null
            },
            onDismiss = { activeConflict = null }
        )
    }
}

@Composable
fun ConflictResolutionDialog(
    conflict: SyncConflict,
    onKeepLocal: () -> Unit,
    onAcceptServer: () -> Unit,
    onDismiss: () -> Unit
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag(SyncStatusTags.CONFLICT_DIALOG),
        title = {
            Text(
                text = "Sync Conflict: ${conflict.entityId}",
                fontWeight = FontWeight.Bold
            )
        },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Text(
                    text = conflict.message,
                    style = MaterialTheme.typography.bodySmall
                )
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = WarningAmberContainer
                ) {
                    Column(modifier = Modifier.padding(10.dp)) {
                        Text(
                            text = "Local Version (${conflict.localVersion})",
                            style = MaterialTheme.typography.labelSmall,
                            fontWeight = FontWeight.Bold,
                            color = WarningAmber
                        )
                        Spacer(modifier = Modifier.height(4.dp))
                        Text(
                            text = conflict.localPayloadJson,
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace
                        )
                    }
                }
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = ElectricBlueContainer
                ) {
                    Column(modifier = Modifier.padding(10.dp)) {
                        Text(
                            text = "Server Version (${conflict.serverVersion})",
                            style = MaterialTheme.typography.labelSmall,
                            fontWeight = FontWeight.Bold,
                            color = ElectricBlue
                        )
                        Spacer(modifier = Modifier.height(4.dp))
                        Text(
                            text = conflict.serverPayloadJson,
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace
                        )
                    }
                }
            }
        },
        confirmButton = {
            Button(
                onClick = onKeepLocal,
                modifier = Modifier.testTag(SyncStatusTags.KEEP_LOCAL_BUTTON)
            ) {
                Text("Keep Local")
            }
        },
        dismissButton = {
            OutlinedButton(
                onClick = onAcceptServer,
                modifier = Modifier.testTag(SyncStatusTags.ACCEPT_SERVER_BUTTON)
            ) {
                Text("Accept Server")
            }
        }
    )
}

private fun formatSyncTime(millis: Long): String {
    return try {
        SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(millis))
    } catch (_: Exception) {
        "$millis"
    }
}
