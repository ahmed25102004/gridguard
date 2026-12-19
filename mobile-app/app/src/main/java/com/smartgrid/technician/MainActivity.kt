package com.smartgrid.technician

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.core.content.ContextCompat
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowForward
import androidx.compose.material.icons.filled.Assignment
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.ElectricalServices
import androidx.compose.material.icons.filled.ExitToApp
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Shield
import androidx.compose.material.icons.filled.SmartToy
import androidx.compose.material.icons.filled.Storage
import androidx.compose.material.icons.filled.Wifi
import androidx.compose.material.icons.filled.WifiOff
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.smartgrid.technician.features.alerts.notifications.LocalNotificationManager
import com.smartgrid.technician.features.alerts.ui.AlertBanner
import com.smartgrid.technician.features.alerts.ui.AlertDetailSheet
import com.smartgrid.technician.features.alerts.ui.AlertUiState
import com.smartgrid.technician.features.alerts.ui.AlertViewModel
import com.smartgrid.technician.features.assets.ui.AssetDetailScreen
import com.smartgrid.technician.features.assets.ui.AssetDetailViewModel
import com.smartgrid.technician.features.assets.ui.AssetListScreen
import com.smartgrid.technician.features.assets.ui.AssetListViewModel
import com.smartgrid.technician.features.assistant.presentation.AiChatScreen
import com.smartgrid.technician.features.assistant.viewmodel.AiChatViewModel
import com.smartgrid.technician.features.scanner.ui.QrScannerScreen
import com.smartgrid.technician.features.scanner.ui.QrScannerViewModel
import com.smartgrid.technician.features.sync.data.ConflictResolution
import com.smartgrid.technician.features.sync.data.SyncUiState
import com.smartgrid.technician.features.sync.ui.SyncStatusWidget
import com.smartgrid.technician.features.workorders.ui.QuickWorkOrderDialog
import com.smartgrid.technician.features.workorders.ui.WorkOrderViewModel
import kotlinx.coroutines.launch
import com.smartgrid.technician.features.auth.AuthState
import com.smartgrid.technician.features.auth.AuthViewModel
import com.smartgrid.technician.features.auth.LoginScreen
import com.smartgrid.technician.features.auth.UserSession
import com.smartgrid.technician.features.tasks.ui.TaskDetailScreen
import com.smartgrid.technician.features.tasks.ui.TaskDetailViewModel
import com.smartgrid.technician.features.tasks.ui.TaskListScreen
import com.smartgrid.technician.features.tasks.ui.TaskListViewModel
import com.smartgrid.technician.features.tasks.ui.WorkLogFormScreen
import com.smartgrid.technician.ui.theme.AppBackground
import com.smartgrid.technician.ui.theme.AppOutline
import com.smartgrid.technician.ui.theme.AppTextPrimary
import com.smartgrid.technician.ui.theme.ElectricBlue
import com.smartgrid.technician.ui.theme.ElectricBlueContainer
import com.smartgrid.technician.ui.theme.SlateBlue
import com.smartgrid.technician.ui.theme.SmartGridTheme
import com.smartgrid.technician.ui.theme.SuccessGreen
import com.smartgrid.technician.ui.theme.SuccessGreenBorder
import com.smartgrid.technician.ui.theme.SuccessGreenContainer
import com.smartgrid.technician.ui.theme.WarningAmber
import com.smartgrid.technician.ui.theme.WarningAmberContainer
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : ComponentActivity() {

    private val authViewModel: AuthViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return AuthViewModel(
                    authRepository = app.container.authRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val assetListViewModel: AssetListViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return AssetListViewModel(
                    assetRepository = app.container.assetRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val assetDetailViewModel: AssetDetailViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return AssetDetailViewModel(
                    assetRepository = app.container.assetRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val taskListViewModel: TaskListViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return TaskListViewModel(
                    taskRepository = app.container.taskRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val taskDetailViewModel: TaskDetailViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return TaskDetailViewModel(
                    taskRepository = app.container.taskRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val aiChatViewModel: AiChatViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return AiChatViewModel(
                    assistantRepository = app.container.assistantRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val alertViewModel: AlertViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return AlertViewModel(
                    alertRepository = app.container.alertRepository,
                    connectivityObserver = app.container.connectivityObserver
                ) as T
            }
        }
    }

    private val workOrderViewModel: WorkOrderViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return WorkOrderViewModel(
                    workOrderRepository = app.container.workOrderRepository
                ) as T
            }
        }
    }

    private val qrScannerViewModel: QrScannerViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val app = application as SmartGridApplication
                return QrScannerViewModel(
                    assetRepository = app.container.assetRepository
                ) as T
            }
        }
    }

    private val pendingDeepLinkAlertId = mutableStateOf<String?>(null)

    private val requestNotificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { /* Permission result handled gracefully by LocalNotificationManager */ }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        intent.getStringExtra(LocalNotificationManager.EXTRA_ALERT_ID)?.let { alertId ->
            pendingDeepLinkAlertId.value = alertId
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(
                    this,
                    Manifest.permission.POST_NOTIFICATIONS
                ) != PackageManager.PERMISSION_GRANTED
            ) {
                requestNotificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }

        intent?.getStringExtra(LocalNotificationManager.EXTRA_ALERT_ID)?.let { alertId ->
            pendingDeepLinkAlertId.value = alertId
        }

        setContent {
            SmartGridTheme {
                val uiState by authViewModel.uiState.collectAsStateWithLifecycle()

                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background
                ) {
                    AnimatedContent(
                        targetState = uiState.authState is AuthState.Authenticated,
                        transitionSpec = { fadeIn() togetherWith fadeOut() },
                        label = "AuthNavigationTransition"
                    ) { isAuthenticated ->
                        if (isAuthenticated && uiState.authState is AuthState.Authenticated) {
                            val authenticatedState = uiState.authState as AuthState.Authenticated
                            val alertUiState by alertViewModel.uiState.collectAsStateWithLifecycle()
                            val app = application as SmartGridApplication
                            val syncUiState by app.container.syncService.syncState.collectAsStateWithLifecycle()
                            val coroutineScope = rememberCoroutineScope()

                            var currentDestination by rememberSaveable { mutableStateOf("dashboard") }
                            var activeAssetId by rememberSaveable { mutableStateOf<String?>(null) }
                            var activeWorkOrderId by rememberSaveable { mutableStateOf<String?>(null) }

                            // Deep-link from Android Alert Notification tap
                            val deepLinkId = pendingDeepLinkAlertId.value
                            LaunchedEffect(deepLinkId) {
                                if (!deepLinkId.isNullOrBlank()) {
                                    currentDestination = "dashboard"
                                    alertViewModel.openAlertDetails(deepLinkId)
                                    pendingDeepLinkAlertId.value = null
                                }
                            }

                            when (currentDestination) {
                                "assets" -> {
                                    BackHandler { currentDestination = "dashboard" }
                                    AssetListScreen(
                                        viewModel = assetListViewModel,
                                        onAssetClick = { asset ->
                                            activeAssetId = asset.id
                                            currentDestination = "detail"
                                        },
                                        onBackClick = { currentDestination = "dashboard" }
                                    )
                                }
                                "detail" -> {
                                    BackHandler { currentDestination = "assets" }
                                    AssetDetailScreen(
                                        assetId = activeAssetId ?: "",
                                        viewModel = assetDetailViewModel,
                                        onBackClick = { currentDestination = "assets" }
                                    )
                                }
                                "tasks" -> {
                                    BackHandler { currentDestination = "dashboard" }
                                    TaskListScreen(
                                        viewModel = taskListViewModel,
                                        onWorkOrderClick = { order ->
                                            activeWorkOrderId = order.id
                                            currentDestination = "task_detail"
                                        },
                                        onBackClick = { currentDestination = "dashboard" }
                                    )
                                }
                                "task_detail" -> {
                                    BackHandler {
                                        taskListViewModel.loadTasks()
                                        currentDestination = "tasks"
                                    }
                                    TaskDetailScreen(
                                        workOrderId = activeWorkOrderId ?: "",
                                        viewModel = taskDetailViewModel,
                                        onOpenWorkLog = { order ->
                                            activeWorkOrderId = order.id
                                            currentDestination = "work_log"
                                        },
                                        onBackClick = {
                                            taskListViewModel.loadTasks()
                                            currentDestination = "tasks"
                                        }
                                    )
                                }
                                "work_log" -> {
                                    BackHandler { currentDestination = "task_detail" }
                                    WorkLogFormScreen(
                                        workOrderId = activeWorkOrderId ?: "",
                                        technicianId = authenticatedState.session.userId,
                                        viewModel = taskDetailViewModel,
                                        onSavedAndBack = { currentDestination = "task_detail" },
                                        onBackClick = { currentDestination = "task_detail" }
                                    )
                                }
                                "assistant" -> {
                                    BackHandler { currentDestination = "dashboard" }
                                    AiChatScreen(
                                        viewModel = aiChatViewModel,
                                        onBackClick = { currentDestination = "dashboard" }
                                    )
                                }
                                "qr_scanner" -> {
                                    BackHandler { currentDestination = "dashboard" }
                                    QrScannerScreen(
                                        viewModel = qrScannerViewModel,
                                        onAssetMatched = { asset ->
                                            activeAssetId = asset.id
                                            currentDestination = "detail"
                                        },
                                        onBackClick = { currentDestination = "dashboard" }
                                    )
                                }
                                else -> {
                                    TechnicianWorkspaceScreen(
                                        session = authenticatedState.session,
                                        isOffline = authenticatedState.isOffline,
                                        alertUiState = alertUiState,
                                        syncUiState = syncUiState,
                                        onSyncNow = {
                                            coroutineScope.launch {
                                                app.container.syncService.syncNow()
                                            }
                                        },
                                        onResolveConflict = { mutationId, resolution ->
                                            coroutineScope.launch {
                                                app.container.syncService.resolveConflict(mutationId, resolution)
                                            }
                                        },
                                        onOpenAlertDetails = { alert ->
                                            alertViewModel.openAlertDetails(alert)
                                        },
                                        onQuickCreateWorkOrder = { alert ->
                                            workOrderViewModel.openForAlert(alert)
                                        },
                                        onRetryAlerts = { alertViewModel.refreshAlerts() },
                                        onNavigateToAssets = { currentDestination = "assets" },
                                        onNavigateToTasks = {
                                            taskListViewModel.loadTasks()
                                            currentDestination = "tasks"
                                        },
                                        onNavigateToAssistant = {
                                            aiChatViewModel.loadHistory()
                                            currentDestination = "assistant"
                                        },
                                        onNavigateToQrScanner = { currentDestination = "qr_scanner" },
                                        onLogout = { authViewModel.logout() }
                                    )
                                }
                            }

                            // Alert Detail Sheet (opened from Banner or Notification tap)
                            alertUiState.selectedAlert?.let { selected ->
                                AlertDetailSheet(
                                    alert = selected,
                                    cachedManualExcerpt = alertUiState.cachedManualExcerpt,
                                    onQuickCreateWorkOrder = { alert ->
                                        workOrderViewModel.openForAlert(alert)
                                    },
                                    onDismiss = { alertViewModel.closeAlertDetails() }
                                )
                            }

                            // Quick-Create Emergency Work Order Dialog
                            QuickWorkOrderDialog(
                                viewModel = workOrderViewModel,
                                technicianId = authenticatedState.session.userId,
                                onWorkOrderCreated = {
                                    taskListViewModel.loadTasks()
                                    alertViewModel.refreshAlerts()
                                }
                            )
                        } else {
                            LoginScreen(viewModel = authViewModel)
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TechnicianWorkspaceScreen(
    session: UserSession,
    isOffline: Boolean,
    alertUiState: AlertUiState,
    syncUiState: SyncUiState,
    onSyncNow: () -> Unit,
    onResolveConflict: (String, ConflictResolution) -> Unit,
    onOpenAlertDetails: (com.smartgrid.technician.features.alerts.data.AlertEntity) -> Unit,
    onQuickCreateWorkOrder: (com.smartgrid.technician.features.alerts.data.AlertEntity) -> Unit,
    onRetryAlerts: () -> Unit,
    onNavigateToAssets: () -> Unit,
    onNavigateToTasks: () -> Unit,
    onNavigateToAssistant: () -> Unit,
    onNavigateToQrScanner: () -> Unit,
    onLogout: () -> Unit,
    modifier: Modifier = Modifier
) {
    Scaffold(
        modifier = modifier.fillMaxSize(),
        containerColor = AppBackground,
        topBar = {
            TopAppBar(
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Default.Bolt,
                            contentDescription = null,
                            tint = Color.White,
                            modifier = Modifier.size(22.dp)
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = "Smart Grid Platform",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                            color = Color.White
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = ElectricBlue,
                    titleContentColor = Color.White
                )
            )
        }
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            // ── EMERGENCY / ROUTINE ANOMALY ALERT BANNER (SPRINT 5) ─────
            AlertBanner(
                uiState = alertUiState,
                onOpenDetails = onOpenAlertDetails,
                onQuickCreateWorkOrder = onQuickCreateWorkOrder,
                onRetry = onRetryAlerts
            )

            // ── OFFLINE-FIRST DELTA SYNC STATUS WIDGET (SPRINT 6) ───────
            SyncStatusWidget(
                syncState = syncUiState,
                onSyncNow = onSyncNow,
                onResolveConflict = onResolveConflict
            )

            // ── PROFILE CARD (Matches Reference Image) ──────────────────
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        modifier = Modifier
                            .size(58.dp)
                            .clip(CircleShape)
                            .background(ElectricBlueContainer),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = Icons.Default.Person,
                            contentDescription = "Technician Avatar",
                            tint = ElectricBlue,
                            modifier = Modifier.size(34.dp)
                        )
                    }

                    Spacer(modifier = Modifier.width(14.dp))

                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = session.name,
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                            color = AppTextPrimary
                        )
                        Text(
                            text = session.role.replaceFirstChar { it.uppercase() },
                            style = MaterialTheme.typography.bodySmall,
                            fontWeight = FontWeight.Medium,
                            color = SlateBlue
                        )
                        Spacer(modifier = Modifier.height(2.dp))
                        Text(
                            text = session.email,
                            style = MaterialTheme.typography.bodySmall,
                            color = SlateBlue
                        )
                    }

                    Icon(
                        imageVector = Icons.Default.CheckCircle,
                        contentDescription = "Verified Session",
                        tint = SuccessGreen,
                        modifier = Modifier.size(22.dp)
                    )
                }
            }

            // ── ACCESS GRANTED / OPERATIONAL MODE BANNER ────────────────
            val bannerBg = if (isOffline) WarningAmberContainer else SuccessGreenContainer
            val bannerBorder = if (isOffline) WarningAmber.copy(alpha = 0.4f) else SuccessGreenBorder
            val bannerTint = if (isOffline) WarningAmber else SuccessGreen

            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
                color = bannerBg,
                border = BorderStroke(1.dp, bannerBorder)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(14.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        modifier = Modifier
                            .size(40.dp)
                            .clip(CircleShape)
                            .background(bannerTint.copy(alpha = 0.14f)),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = if (isOffline) Icons.Default.WifiOff else Icons.Default.Shield,
                            contentDescription = null,
                            tint = bannerTint,
                            modifier = Modifier.size(22.dp)
                        )
                    }

                    Spacer(modifier = Modifier.width(12.dp))

                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = if (isOffline) "Offline Operational Mode" else "Access Granted • Online Synced",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                            color = bannerTint
                        )
                        Spacer(modifier = Modifier.height(2.dp))
                        Text(
                            text = if (isOffline) {
                                "Working locally from AES-256 SQLCipher encrypted cache"
                            } else {
                                "Authenticated technician session active via FastAPI"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = bannerTint.copy(alpha = 0.85f)
                        )
                    }
                }
            }

            // ── QR CODE ASSET SCANNER ACTION CARD (SPRINT 6) ────────────
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .clickable(onClick = onNavigateToQrScanner),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(48.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(ElectricBlueContainer),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = Icons.Default.QrCodeScanner,
                                contentDescription = null,
                                tint = ElectricBlue,
                                modifier = Modifier.size(26.dp)
                            )
                        }
                        Spacer(modifier = Modifier.width(14.dp))
                        Column {
                            Text(
                                text = "Scan Asset QR Tag",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                color = AppTextPrimary
                            )
                            Spacer(modifier = Modifier.height(2.dp))
                            Text(
                                text = "Instant Equipment Lookup via Camera",
                                style = MaterialTheme.typography.bodySmall,
                                color = SlateBlue
                            )
                        }
                    }
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowForward,
                        contentDescription = "Navigate to QR Scanner",
                        tint = ElectricBlue
                    )
                }
            }

            // ── TECHNICAL AI ASSISTANT ACTION CARD (SPRINT 4) ───────────
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .clickable(onClick = onNavigateToAssistant),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(48.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(ElectricBlueContainer),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = Icons.Default.SmartToy,
                                contentDescription = null,
                                tint = ElectricBlue,
                                modifier = Modifier.size(26.dp)
                            )
                        }
                        Spacer(modifier = Modifier.width(14.dp))
                        Column {
                            Text(
                                text = "Technical AI Assistant",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                color = AppTextPrimary
                            )
                            Spacer(modifier = Modifier.height(2.dp))
                            Text(
                                text = "RAG Q&A, Citations & Offline OEM Manuals",
                                style = MaterialTheme.typography.bodySmall,
                                color = SlateBlue
                            )
                        }
                    }
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowForward,
                        contentDescription = "Navigate to Technical AI Assistant",
                        tint = ElectricBlue
                    )
                }
            }

            // ── ASSIGNED WORK ORDERS ACTION CARD (SPRINT 3) ─────────────
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .clickable(onClick = onNavigateToTasks),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(48.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(ElectricBlueContainer),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = Icons.Default.Assignment,
                                contentDescription = null,
                                tint = ElectricBlue,
                                modifier = Modifier.size(26.dp)
                            )
                        }
                        Spacer(modifier = Modifier.width(14.dp))
                        Column {
                            Text(
                                text = "Assigned Work Orders",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                color = AppTextPrimary
                            )
                            Spacer(modifier = Modifier.height(2.dp))
                            Text(
                                text = "Priority Tasks, Status Flow & Work Logs",
                                style = MaterialTheme.typography.bodySmall,
                                color = SlateBlue
                            )
                        }
                    }
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowForward,
                        contentDescription = "Navigate to Assigned Work Orders",
                        tint = ElectricBlue
                    )
                }
            }

            // ── SUBSTATION ASSET REGISTRY ACTION CARD ───────────────────
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .clickable(onClick = onNavigateToAssets),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(48.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(ElectricBlueContainer),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = Icons.Default.ElectricalServices,
                                contentDescription = null,
                                tint = ElectricBlue,
                                modifier = Modifier.size(26.dp)
                            )
                        }
                        Spacer(modifier = Modifier.width(14.dp))
                        Column {
                            Text(
                                text = "Substation Asset Registry",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                color = AppTextPrimary
                            )
                            Spacer(modifier = Modifier.height(2.dp))
                            Text(
                                text = "Transformers, Circuit Breakers & Cables",
                                style = MaterialTheme.typography.bodySmall,
                                color = SlateBlue
                            )
                        }
                    }
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowForward,
                        contentDescription = "Navigate to Asset Registry",
                        tint = ElectricBlue
                    )
                }
            }

            // ── SECURITY & SESSION STATUS SECTION ───────────────────────
            Text(
                text = "Security & Session Status",
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.Bold,
                color = AppTextPrimary,
                modifier = Modifier.padding(top = 4.dp, start = 2.dp)
            )

            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    StatusItem(
                        icon = Icons.Default.Lock,
                        title = "Android Keystore Vault",
                        description = "Hardware-backed master key & AES-256-GCM tokens"
                    )

                    StatusItem(
                        icon = Icons.Default.Storage,
                        title = "Local Encrypted Database",
                        description = "SQLCipher AES-256 encrypted SQLite storage"
                    )

                    StatusItem(
                        icon = if (isOffline) Icons.Default.WifiOff else Icons.Default.Wifi,
                        title = "JWT Session Active",
                        description = "Token expires: ${formatTimestamp(session.expiresAt)}"
                    )
                }
            }

            Spacer(modifier = Modifier.height(6.dp))

            // ── LOGOUT ACTION BUTTON ────────────────────────────────────
            OutlinedButton(
                onClick = onLogout,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(50.dp),
                shape = RoundedCornerShape(14.dp),
                border = BorderStroke(1.2.dp, MaterialTheme.colorScheme.error.copy(alpha = 0.5f)),
                colors = ButtonDefaults.outlinedButtonColors(
                    containerColor = Color.White,
                    contentColor = MaterialTheme.colorScheme.error
                )
            ) {
                Icon(
                    imageVector = Icons.Default.ExitToApp,
                    contentDescription = "Logout Icon",
                    modifier = Modifier.size(18.dp)
                )
                Spacer(modifier = Modifier.width(8.dp))
                Text(
                    text = "End Secure Session (Logout)",
                    fontWeight = FontWeight.SemiBold
                )
            }

            Spacer(modifier = Modifier.height(8.dp))
        }
    }
}

@Composable
fun StatusItem(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    title: String,
    description: String
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.fillMaxWidth()
    ) {
        Box(
            modifier = Modifier
                .size(38.dp)
                .clip(CircleShape)
                .background(ElectricBlueContainer),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = ElectricBlue,
                modifier = Modifier.size(20.dp)
            )
        }
        Spacer(modifier = Modifier.width(12.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = title,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
                color = AppTextPrimary
            )
            Text(
                text = description,
                style = MaterialTheme.typography.bodySmall,
                color = SlateBlue
            )
        }
        Icon(
            imageVector = Icons.Default.CheckCircle,
            contentDescription = null,
            tint = SuccessGreen,
            modifier = Modifier.size(18.dp)
        )
    }
}

private fun formatTimestamp(millis: Long): String {
    return try {
        val sdf = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault())
        sdf.format(Date(millis))
    } catch (_: Exception) {
        "$millis"
    }
}
