package com.smartgrid.technician.core.di

import android.content.Context
import com.smartgrid.technician.BuildConfig
import com.smartgrid.technician.core.database.ChatHistoryDao
import com.smartgrid.technician.core.database.LocalDb
import com.smartgrid.technician.core.database.SqlCipherChatHistoryDao
import com.smartgrid.technician.core.database.SqlCipherLocalDb
import com.smartgrid.technician.core.database.SqlCipherWorkOrderDao
import com.smartgrid.technician.core.database.WorkOrderDao
import com.smartgrid.technician.core.network.ApiClient
import com.smartgrid.technician.core.network.ApiService
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.core.network.NetworkConnectivityObserver
import com.smartgrid.technician.core.security.KeystoreSecureStorage
import com.smartgrid.technician.core.security.SecureStorage
import com.smartgrid.technician.features.assets.data.AssetRepository
import com.smartgrid.technician.features.assets.data.AssetRepositoryImpl
import com.smartgrid.technician.features.alerts.data.AlertDao
import com.smartgrid.technician.features.alerts.data.AlertRepository
import com.smartgrid.technician.features.alerts.data.AlertRepositoryImpl
import com.smartgrid.technician.features.alerts.data.AlertService
import com.smartgrid.technician.features.alerts.data.ConfigurableAlertService
import com.smartgrid.technician.features.alerts.data.SqlCipherAlertDao
import com.smartgrid.technician.features.alerts.notifications.LocalNotificationManager
import com.smartgrid.technician.features.assistant.repository.AssistantRemoteDataSource
import com.smartgrid.technician.features.assistant.repository.AssistantRepository
import com.smartgrid.technician.features.assistant.repository.AssistantRepositoryImpl
import com.smartgrid.technician.features.assistant.repository.ConfigurableAssistantRemoteDataSource
import com.smartgrid.technician.features.auth.AuthRepository
import com.smartgrid.technician.features.auth.AuthRepositoryImpl
import com.smartgrid.technician.features.tasks.data.TaskRepository
import com.smartgrid.technician.features.tasks.data.TaskRepositoryImpl
import com.smartgrid.technician.features.sync.data.ConfigurableSyncRemoteDataSource
import com.smartgrid.technician.features.sync.data.MutationQueue
import com.smartgrid.technician.features.sync.data.SqlCipherMutationQueue
import com.smartgrid.technician.features.sync.data.SyncRemoteDataSource
import com.smartgrid.technician.features.sync.data.SyncService
import com.smartgrid.technician.features.sync.data.SyncServiceImpl
import com.smartgrid.technician.features.workorders.data.WorkOrderRepository
import com.smartgrid.technician.features.workorders.data.WorkOrderRepositoryImpl
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob

/**
 * Dependency container providing core and feature singletons for the application.
 */
interface AppContainer {
    val secureStorage: SecureStorage
    val localDb: LocalDb
    val workOrderDao: WorkOrderDao
    val chatHistoryDao: ChatHistoryDao
    val alertDao: AlertDao
    val mutationQueue: MutationQueue
    val localNotificationManager: LocalNotificationManager
    val connectivityObserver: ConnectivityObserver
    val apiService: ApiService
    val authRepository: AuthRepository
    val assetRepository: AssetRepository
    val taskRepository: TaskRepository
    val assistantRepository: AssistantRepository
    val alertRepository: AlertRepository
    val workOrderRepository: WorkOrderRepository
    val syncService: SyncService
}

class DefaultAppContainer(private val context: Context) : AppContainer {

    override val secureStorage: SecureStorage by lazy {
        KeystoreSecureStorage(context)
    }

    override val localDb: LocalDb by lazy {
        SqlCipherLocalDb(context).apply {
            // Unlock/initialize encrypted SQLCipher database using Android Keystore AES-256 passphrase
            try {
                val passphrase = secureStorage.getOrCreateDatabasePassphrase()
                initialize(passphrase)
            } catch (_: Exception) {}
        }
    }

    override val workOrderDao: WorkOrderDao by lazy {
        SqlCipherWorkOrderDao(localDb as SqlCipherLocalDb)
    }

    override val chatHistoryDao: ChatHistoryDao by lazy {
        SqlCipherChatHistoryDao(localDb as SqlCipherLocalDb)
    }

    override val alertDao: AlertDao by lazy {
        SqlCipherAlertDao(localDb as SqlCipherLocalDb)
    }

    override val mutationQueue: MutationQueue by lazy {
        SqlCipherMutationQueue(localDb as SqlCipherLocalDb)
    }

    private val appScope by lazy {
        CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }

    override val localNotificationManager: LocalNotificationManager by lazy {
        LocalNotificationManager(context)
    }

    override val connectivityObserver: ConnectivityObserver by lazy {
        NetworkConnectivityObserver(context)
    }

    private val okHttpClient by lazy {
        ApiClient.createOkHttpClient(
            tokenProvider = { secureStorage.getAccessToken() },
            isDebug = BuildConfig.DEBUG
        )
    }

    override val apiService: ApiService by lazy {
        ApiClient.createApiService(okHttpClient = okHttpClient)
    }

    override val authRepository: AuthRepository by lazy {
        AuthRepositoryImpl(
            apiService = apiService,
            secureStorage = secureStorage,
            connectivityObserver = connectivityObserver
        )
    }

    override val assetRepository: AssetRepository by lazy {
        AssetRepositoryImpl(
            apiService = apiService,
            localDb = localDb,
            connectivityObserver = connectivityObserver
        )
    }

    override val taskRepository: TaskRepository by lazy {
        TaskRepositoryImpl(
            workOrderDao = workOrderDao
        )
    }

    private val assistantRemoteDataSource: AssistantRemoteDataSource by lazy {
        ConfigurableAssistantRemoteDataSource(
            okHttpClient = okHttpClient,
            tokenProvider = { secureStorage.getAccessToken() }
        )
    }

    override val assistantRepository: AssistantRepository by lazy {
        AssistantRepositoryImpl(
            chatHistoryDao = chatHistoryDao,
            remoteDataSource = assistantRemoteDataSource,
            connectivityObserver = connectivityObserver
        )
    }

    private val alertService: AlertService by lazy {
        ConfigurableAlertService()
    }

    override val alertRepository: AlertRepository by lazy {
        AlertRepositoryImpl(
            alertDao = alertDao,
            chatHistoryDao = chatHistoryDao,
            alertService = alertService
        )
    }

    override val workOrderRepository: WorkOrderRepository by lazy {
        WorkOrderRepositoryImpl(
            workOrderDao = workOrderDao,
            alertRepository = alertRepository
        )
    }

    private val syncRemoteDataSource: SyncRemoteDataSource by lazy {
        ConfigurableSyncRemoteDataSource(
            okHttpClient = okHttpClient,
            tokenProvider = { secureStorage.getAccessToken() }
        )
    }

    override val syncService: SyncService by lazy {
        SyncServiceImpl(
            mutationQueue = mutationQueue,
            workOrderDao = workOrderDao,
            remoteDataSource = syncRemoteDataSource,
            connectivityObserver = connectivityObserver,
            serviceScope = appScope
        )
    }
}
