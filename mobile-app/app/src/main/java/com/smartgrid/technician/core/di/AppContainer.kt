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
import com.smartgrid.technician.features.assistant.repository.AssistantRemoteDataSource
import com.smartgrid.technician.features.assistant.repository.AssistantRepository
import com.smartgrid.technician.features.assistant.repository.AssistantRepositoryImpl
import com.smartgrid.technician.features.assistant.repository.ConfigurableAssistantRemoteDataSource
import com.smartgrid.technician.features.auth.AuthRepository
import com.smartgrid.technician.features.auth.AuthRepositoryImpl
import com.smartgrid.technician.features.tasks.data.TaskRepository
import com.smartgrid.technician.features.tasks.data.TaskRepositoryImpl

/**
 * Dependency container providing core and feature singletons for the application.
 */
interface AppContainer {
    val secureStorage: SecureStorage
    val localDb: LocalDb
    val workOrderDao: WorkOrderDao
    val chatHistoryDao: ChatHistoryDao
    val connectivityObserver: ConnectivityObserver
    val apiService: ApiService
    val authRepository: AuthRepository
    val assetRepository: AssetRepository
    val taskRepository: TaskRepository
    val assistantRepository: AssistantRepository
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
}
