package com.smartgrid.technician.features.alerts.ui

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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.NotificationsActive
import androidx.compose.material.icons.filled.Warning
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.smartgrid.technician.features.alerts.data.AlertEntity
import com.smartgrid.technician.features.alerts.data.AlertPriority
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

object AlertBannerTags {
    const val BANNER_CARD = "alert_banner_card"
    const val PRIORITY_BADGE = "alert_banner_priority_badge"
    const val DETAILS_BUTTON = "alert_banner_details_btn"
    const val QUICK_WO_BUTTON = "alert_banner_quick_wo_btn"
    const val LOADING_STATE = "alert_banner_loading"
    const val EMPTY_STATE = "alert_banner_empty"
    const val ERROR_STATE = "alert_banner_error"
}

/**
 * Emergency / Routine Grid Anomaly Alert Banner displayed at the top of the technician home screen.
 */
@Composable
fun AlertBanner(
    uiState: AlertUiState,
    onOpenDetails: (AlertEntity) -> Unit,
    onQuickCreateWorkOrder: (AlertEntity) -> Unit,
    onRetry: () -> Unit,
    modifier: Modifier = Modifier
) {
    when {
        uiState.isLoading && uiState.alerts.isEmpty() -> {
            Card(
                modifier = modifier
                    .fillMaxWidth()
                    .testTag(AlertBannerTags.LOADING_STATE),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                    Spacer(modifier = Modifier.width(12.dp))
                    Text(
                        text = "Checking grid anomaly telemetry...",
                        style = MaterialTheme.typography.bodyMedium
                    )
                }
            }
        }
        uiState.errorMessage != null && uiState.alerts.isEmpty() -> {
            Card(
                modifier = modifier
                    .fillMaxWidth()
                    .testTag(AlertBannerTags.ERROR_STATE),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = ErrorRedContainer),
                border = BorderStroke(1.dp, ErrorRed.copy(alpha = 0.5f))
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(14.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text(
                        text = uiState.errorMessage,
                        style = MaterialTheme.typography.bodySmall,
                        color = ErrorRed,
                        modifier = Modifier.weight(1f)
                    )
                    OutlinedButton(onClick = onRetry) {
                        Text("Retry")
                    }
                }
            }
        }
        uiState.primaryBannerAlert == null -> {
            Card(
                modifier = modifier
                    .fillMaxWidth()
                    .testTag(AlertBannerTags.EMPTY_STATE),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = SuccessGreenContainer),
                border = BorderStroke(1.dp, SuccessGreen.copy(alpha = 0.35f))
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(14.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Icon(
                        imageVector = Icons.Default.CheckCircle,
                        contentDescription = null,
                        tint = SuccessGreen,
                        modifier = Modifier.size(22.dp)
                    )
                    Spacer(modifier = Modifier.width(10.dp))
                    Text(
                        text = "All substation telemetry within normal limits.",
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = SuccessGreen
                    )
                }
            }
        }
        else -> {
            val alert = uiState.primaryBannerAlert!!
            val isEmergency = alert.priority == AlertPriority.EMERGENCY
            val containerBg = if (isEmergency) ErrorRedContainer else WarningAmberContainer
            val accentColor = if (isEmergency) ErrorRed else WarningAmber
            val badgeBg = if (isEmergency) ErrorRed else ElectricBlue

            Card(
                modifier = modifier
                    .fillMaxWidth()
                    .testTag(AlertBannerTags.BANNER_CARD),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = containerBg),
                border = BorderStroke(1.5.dp, accentColor.copy(alpha = 0.7f)),
                elevation = CardDefaults.cardElevation(defaultElevation = if (isEmergency) 4.dp else 2.dp)
            ) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(
                                imageVector = if (isEmergency) {
                                    Icons.Default.Warning
                                } else {
                                    Icons.Default.NotificationsActive
                                },
                                contentDescription = null,
                                tint = accentColor,
                                modifier = Modifier.size(22.dp)
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = badgeBg,
                                modifier = Modifier.testTag(AlertBannerTags.PRIORITY_BADGE)
                            ) {
                                Text(
                                    text = "${alert.priority.displayName.uppercase()} ALERT",
                                    style = MaterialTheme.typography.labelSmall,
                                    fontWeight = FontWeight.ExtraBold,
                                    color = Color.White,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp)
                                )
                            }
                        }

                        Text(
                            text = formatAlertTimestamp(alert.detectedAt),
                            style = MaterialTheme.typography.labelSmall,
                            color = accentColor,
                            fontWeight = FontWeight.Medium
                        )
                    }

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Surface(
                            shape = RoundedCornerShape(6.dp),
                            color = ElectricBlueContainer
                        ) {
                            Text(
                                text = alert.assetId,
                                style = MaterialTheme.typography.labelMedium,
                                fontWeight = FontWeight.Bold,
                                fontFamily = FontFamily.Monospace,
                                color = ElectricBlue,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp)
                            )
                        }
                        Text(
                            text = alert.anomalyType,
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                            color = accentColor,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    }

                    Text(
                        text = alert.shortDescription,
                        style = MaterialTheme.typography.bodySmall,
                        color = Color(0xFF1F2933),
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        OutlinedButton(
                            onClick = { onOpenDetails(alert) },
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, accentColor),
                            modifier = Modifier
                                .weight(1f)
                                .testTag(AlertBannerTags.DETAILS_BUTTON)
                        ) {
                            Icon(
                                imageVector = Icons.Default.Info,
                                contentDescription = null,
                                tint = accentColor,
                                modifier = Modifier.size(16.dp)
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = "Details",
                                color = accentColor,
                                fontWeight = FontWeight.Bold
                            )
                        }

                        Button(
                            onClick = { onQuickCreateWorkOrder(alert) },
                            enabled = alert.linkedWorkOrderId == null,
                            shape = RoundedCornerShape(10.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = accentColor),
                            modifier = Modifier
                                .weight(1.3f)
                                .testTag(AlertBannerTags.QUICK_WO_BUTTON)
                        ) {
                            Icon(
                                imageVector = Icons.Default.Build,
                                contentDescription = null,
                                tint = Color.White,
                                modifier = Modifier.size(16.dp)
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = if (alert.linkedWorkOrderId != null) {
                                    "WO Linked"
                                } else {
                                    "Quick Work Order"
                                },
                                color = Color.White,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1
                            )
                        }
                    }
                }
            }
        }
    }
}

private fun formatAlertTimestamp(millis: Long): String {
    return try {
        SimpleDateFormat("HH:mm • MMM dd", Locale.getDefault()).format(Date(millis))
    } catch (_: Exception) {
        "$millis"
    }
}
