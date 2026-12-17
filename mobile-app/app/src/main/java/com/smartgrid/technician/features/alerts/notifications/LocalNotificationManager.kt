package com.smartgrid.technician.features.alerts.notifications

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.smartgrid.technician.MainActivity
import com.smartgrid.technician.R
import com.smartgrid.technician.features.alerts.data.AlertEntity
import com.smartgrid.technician.features.alerts.data.AlertPriority
import java.util.Collections

/**
 * Manages Android notification channels and dispatches Emergency and Routine
 * anomaly notifications with duplicate suppression and deep-link navigation.
 */
class LocalNotificationManager(
    private val context: Context
) {
    private val notifiedIds: MutableSet<String> = Collections.synchronizedSet(mutableSetOf())

    companion object {
        const val CHANNEL_EMERGENCY = "grid_emergency_alerts"
        const val CHANNEL_ROUTINE = "grid_routine_alerts"
        const val EXTRA_ALERT_ID = "extra_alert_id"
    }

    init {
        ensureNotificationChannels()
    }

    fun ensureNotificationChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            ?: return

        val alarmSound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
        val alarmAttrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build()

        val emergencyChannel = NotificationChannel(
            CHANNEL_EMERGENCY,
            "Emergency Grid Alerts",
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = "Critical substation and transformer telemetry threshold breaches."
            enableLights(true)
            lightColor = Color.RED
            enableVibration(true)
            vibrationPattern = longArrayOf(0L, 450L, 200L, 450L, 200L, 450L)
            setSound(alarmSound, alarmAttrs)
        }

        val routineSound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
        val routineAttrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_NOTIFICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build()

        val routineChannel = NotificationChannel(
            CHANNEL_ROUTINE,
            "Routine Grid Alerts",
            NotificationManager.IMPORTANCE_DEFAULT
        ).apply {
            description = "Routine maintenance and non-critical telemetry warnings."
            enableLights(true)
            lightColor = Color.BLUE
            enableVibration(true)
            vibrationPattern = longArrayOf(0L, 250L)
            setSound(routineSound, routineAttrs)
        }

        manager.createNotificationChannel(emergencyChannel)
        manager.createNotificationChannel(routineChannel)
    }

    fun hasNotificationPermission(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    /**
     * Dispatches a local notification for [alert] if not already notified.
     * Returns true if a notification was posted, false if suppressed as duplicate or unpermitted.
     */
    fun notifyAlert(alert: AlertEntity): Boolean {
        if (alert.notified || !notifiedIds.add(alert.alertId)) {
            return false
        }
        if (!hasNotificationPermission()) {
            return false
        }

        ensureNotificationChannels()

        val isEmergency = alert.priority == AlertPriority.EMERGENCY
        val channelId = if (isEmergency) CHANNEL_EMERGENCY else CHANNEL_ROUTINE
        val title = if (isEmergency) {
            "EMERGENCY: ${alert.assetId} — ${alert.anomalyType}"
        } else {
            "Routine Alert: ${alert.assetId} — ${alert.anomalyType}"
        }
        val body = "${alert.telemetryValue} (${alert.substationLocation}). ${alert.shortDescription}"

        val contentIntent = buildDeepLinkPendingIntent(alert.alertId)

        val builder = NotificationCompat.Builder(context, channelId)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(
                if (isEmergency) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT
            )
            .setCategory(
                if (isEmergency) NotificationCompat.CATEGORY_ALARM else NotificationCompat.CATEGORY_STATUS
            )
            .setColor(if (isEmergency) Color.parseColor("#C62828") else Color.parseColor("#1565C0"))
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(contentIntent)

        return try {
            NotificationManagerCompat.from(context).notify(alert.alertId.hashCode(), builder.build())
            true
        } catch (_: SecurityException) {
            false
        }
    }

    fun buildDeepLinkPendingIntent(alertId: String): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra(EXTRA_ALERT_ID, alertId)
        }
        return PendingIntent.getActivity(
            context,
            alertId.hashCode(),
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    fun wasNotified(alertId: String): Boolean = notifiedIds.contains(alertId)
}
