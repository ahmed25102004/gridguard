package com.smartgrid.technician.features.assistant.repository

import com.google.gson.Gson
import com.smartgrid.technician.core.database.ChatHistoryDao
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.features.assistant.domain.AssistantStreamEvent
import com.smartgrid.technician.features.assistant.domain.ChatMessage
import com.smartgrid.technician.features.assistant.domain.CitationReference
import com.smartgrid.technician.features.assistant.domain.ManualExcerpt
import com.smartgrid.technician.features.assistant.domain.MessageRole
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.SocketTimeoutException
import java.util.UUID

/**
 * Clean abstraction for a remote RAG AI assistant endpoint.
 */
interface AssistantRemoteDataSource {
    fun isConfigured(): Boolean
    fun streamQuery(
        question: String,
        conversationId: String,
        history: List<ChatMessage>
    ): Flow<AssistantStreamEvent>
}

/**
 * Configurable OkHttp SSE/streaming integration point for the AI backend.
 * By default [endpointUrl] is null because no live RAG endpoint is deployed in the repository.
 */
class ConfigurableAssistantRemoteDataSource(
    private val okHttpClient: OkHttpClient,
    private val tokenProvider: () -> String?,
    @Volatile var endpointUrl: String? = null,
    private val gson: Gson = Gson()
) : AssistantRemoteDataSource {

    override fun isConfigured(): Boolean = !endpointUrl.isNullOrBlank()

    override fun streamQuery(
        question: String,
        conversationId: String,
        history: List<ChatMessage>
    ): Flow<AssistantStreamEvent> = flow {
        val url = endpointUrl?.trim()
        if (url.isNullOrBlank()) {
            emit(
                AssistantStreamEvent.Error(
                    message = "AI backend endpoint is not configured.",
                    isTimeout = false
                )
            )
            return@flow
        }

        val payload = gson.toJson(
            mapOf(
                "conversation_id" to conversationId,
                "question" to question
            )
        )
        val requestBuilder = Request.Builder()
            .url(url)
            .post(payload.toRequestBody("application/json; charset=utf-8".toMediaType()))
            .header("Accept", "text/event-stream")

        tokenProvider()?.takeIf { it.isNotBlank() }?.let { token ->
            requestBuilder.header("Authorization", "Bearer $token")
        }

        try {
            okHttpClient.newCall(requestBuilder.build()).execute().use { response ->
                if (!response.isSuccessful) {
                    emit(
                        AssistantStreamEvent.Error(
                            message = "Assistant service returned HTTP ${response.code}.",
                            isTimeout = response.code == 408 || response.code == 504
                        )
                    )
                    return@flow
                }

                val body = response.body
                if (body == null) {
                    emit(AssistantStreamEvent.Error("Assistant service returned an empty response."))
                    return@flow
                }

                val buffer = StringBuilder()
                body.source().use { source ->
                    while (!source.exhausted()) {
                        val line = source.readUtf8Line() ?: break
                        if (line.startsWith("data:")) {
                            val chunk = line.removePrefix("data:").trimStart()
                            if (chunk == "[DONE]") break
                            if (chunk.isNotEmpty()) {
                                buffer.append(chunk).append("\n")
                                emit(AssistantStreamEvent.Chunk(chunk + "\n"))
                            }
                        } else if (line.isNotBlank()) {
                            buffer.append(line).append("\n")
                            emit(AssistantStreamEvent.Chunk(line + "\n"))
                        }
                    }
                }

                emit(
                    AssistantStreamEvent.Completed(
                        fullText = buffer.toString().trim(),
                        citations = emptyList(),
                        isOfflineFallback = false
                    )
                )
            }
        } catch (e: SocketTimeoutException) {
            emit(
                AssistantStreamEvent.Error(
                    message = "Assistant request timed out. Please check your connection.",
                    isTimeout = true
                )
            )
        } catch (e: IOException) {
            emit(
                AssistantStreamEvent.Error(
                    message = "Network error while contacting assistant service: ${e.message}",
                    isTimeout = false
                )
            )
        } catch (e: Exception) {
            emit(
                AssistantStreamEvent.Error(
                    message = "Unexpected assistant error: ${e.message}",
                    isTimeout = false
                )
            )
        }
    }
}

sealed class AssistantTurnUpdate {
    data class ValidationError(val message: String) : AssistantTurnUpdate()
    data class UserMessageSaved(val message: ChatMessage) : AssistantTurnUpdate()
    data class AssistantStreaming(val message: ChatMessage) : AssistantTurnUpdate()
    data class AssistantCompleted(val message: ChatMessage) : AssistantTurnUpdate()
    data class AssistantFailed(val message: ChatMessage, val error: String) : AssistantTurnUpdate()
}

interface AssistantRepository {
    suspend fun seedManualExcerptsIfEmpty(excerpts: List<ManualExcerpt>)
    suspend fun getConversationHistory(conversationId: String): Result<List<ChatMessage>>
    suspend fun clearConversation(conversationId: String): Result<Unit>
    suspend fun getCachedManualExcerpt(sourceTitle: String, pageNumber: Int): Result<ManualExcerpt?>
    suspend fun getAllCachedManuals(): Result<List<ManualExcerpt>>
    fun sendQuestion(conversationId: String, question: String): Flow<AssistantTurnUpdate>
}

class AssistantRepositoryImpl(
    private val chatHistoryDao: ChatHistoryDao,
    private val remoteDataSource: AssistantRemoteDataSource,
    private val connectivityObserver: ConnectivityObserver,
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
    private val streamChunkDelayMs: Long = 18L
) : AssistantRepository {

    override suspend fun seedManualExcerptsIfEmpty(excerpts: List<ManualExcerpt>) =
        withContext(ioDispatcher) {
            if (chatHistoryDao.getManualExcerptCount() == 0) {
                chatHistoryDao.upsertManualExcerpts(excerpts)
            }
            Unit
        }

    override suspend fun getConversationHistory(conversationId: String): Result<List<ChatMessage>> =
        withContext(ioDispatcher) {
            try {
                Result.success(chatHistoryDao.getMessagesForConversation(conversationId))
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    override suspend fun clearConversation(conversationId: String): Result<Unit> =
        withContext(ioDispatcher) {
            try {
                chatHistoryDao.clearConversation(conversationId)
                Result.success(Unit)
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    override suspend fun getCachedManualExcerpt(
        sourceTitle: String,
        pageNumber: Int
    ): Result<ManualExcerpt?> = withContext(ioDispatcher) {
        try {
            Result.success(chatHistoryDao.getManualExcerpt(sourceTitle, pageNumber))
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    override suspend fun getAllCachedManuals(): Result<List<ManualExcerpt>> =
        withContext(ioDispatcher) {
            try {
                Result.success(chatHistoryDao.getAllManualExcerpts())
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    override fun sendQuestion(
        conversationId: String,
        question: String
    ): Flow<AssistantTurnUpdate> = flow {
        val trimmed = question.trim()
        if (trimmed.isEmpty()) {
            emit(AssistantTurnUpdate.ValidationError("Please enter a technical question."))
            return@flow
        }

        val userMsg = ChatMessage(
            id = "msg_${UUID.randomUUID()}",
            conversationId = conversationId,
            role = MessageRole.USER,
            content = trimmed,
            createdAt = System.currentTimeMillis()
        )
        chatHistoryDao.insertOrUpdateMessage(userMsg)
        emit(AssistantTurnUpdate.UserMessageSaved(userMsg))

        val assistantId = "msg_${UUID.randomUUID()}"
        val assistantCreatedAt = System.currentTimeMillis()
        val isOnline = connectivityObserver.isConnected()

        if (isOnline && remoteDataSource.isConfigured()) {
            val history = chatHistoryDao.getMessagesForConversation(conversationId)
            val streamBuilder = StringBuilder()
            var completedHandled = false

            remoteDataSource.streamQuery(trimmed, conversationId, history).collect { event ->
                when (event) {
                    is AssistantStreamEvent.Chunk -> {
                        streamBuilder.append(event.textDelta)
                        emit(
                            AssistantTurnUpdate.AssistantStreaming(
                                ChatMessage(
                                    id = assistantId,
                                    conversationId = conversationId,
                                    role = MessageRole.ASSISTANT,
                                    content = streamBuilder.toString(),
                                    isStreaming = true,
                                    createdAt = assistantCreatedAt
                                )
                            )
                        )
                    }
                    is AssistantStreamEvent.Completed -> {
                        completedHandled = true
                        val finalMsg = ChatMessage(
                            id = assistantId,
                            conversationId = conversationId,
                            role = MessageRole.ASSISTANT,
                            content = event.fullText.ifBlank { streamBuilder.toString() },
                            citations = event.citations,
                            isStreaming = false,
                            isOfflineFallback = event.isOfflineFallback,
                            createdAt = assistantCreatedAt
                        )
                        chatHistoryDao.insertOrUpdateMessage(finalMsg)
                        emit(AssistantTurnUpdate.AssistantCompleted(finalMsg))
                    }
                    is AssistantStreamEvent.Error -> {
                        completedHandled = true
                        // Attempt offline cached manual fallback on network failure/timeout
                        val cachedMatches = chatHistoryDao.searchManualExcerpts(trimmed)
                        if (cachedMatches.isNotEmpty()) {
                            val fallbackMsg = buildCachedManualMessage(
                                assistantId = assistantId,
                                conversationId = conversationId,
                                createdAt = assistantCreatedAt,
                                matches = cachedMatches,
                                prefixNote = "**Network notice:** ${event.message} Showing verified **offline cached manual** guidance:\n\n"
                            )
                            chatHistoryDao.insertOrUpdateMessage(fallbackMsg)
                            emit(AssistantTurnUpdate.AssistantCompleted(fallbackMsg))
                        } else {
                            val errMsg = ChatMessage(
                                id = assistantId,
                                conversationId = conversationId,
                                role = MessageRole.ASSISTANT,
                                content = event.message,
                                isStreaming = false,
                                isOfflineFallback = true,
                                errorMessage = event.message,
                                createdAt = assistantCreatedAt
                            )
                            chatHistoryDao.insertOrUpdateMessage(errMsg)
                            emit(AssistantTurnUpdate.AssistantFailed(errMsg, event.message))
                        }
                    }
                }
            }

            if (!completedHandled && streamBuilder.isNotEmpty()) {
                val finalMsg = ChatMessage(
                    id = assistantId,
                    conversationId = conversationId,
                    role = MessageRole.ASSISTANT,
                    content = streamBuilder.toString(),
                    isStreaming = false,
                    createdAt = assistantCreatedAt
                )
                chatHistoryDao.insertOrUpdateMessage(finalMsg)
                emit(AssistantTurnUpdate.AssistantCompleted(finalMsg))
            }
        } else {
            // Offline or AI backend not yet configured: serve ONLY verified local SQLCipher manual excerpts
            val matches = chatHistoryDao.searchManualExcerpts(trimmed)
            if (matches.isEmpty()) {
                val reason = if (!isOnline) {
                    "Offline mode: No cached manual excerpt matched \"$trimmed\". Connect to the AI backend or try one of the quick queries."
                } else {
                    "Live AI backend endpoint is not configured, and no cached manual excerpt matched \"$trimmed\"."
                }
                val errMsg = ChatMessage(
                    id = assistantId,
                    conversationId = conversationId,
                    role = MessageRole.ASSISTANT,
                    content = reason,
                    isStreaming = false,
                    isOfflineFallback = true,
                    errorMessage = reason,
                    createdAt = assistantCreatedAt
                )
                chatHistoryDao.insertOrUpdateMessage(errMsg)
                emit(AssistantTurnUpdate.AssistantFailed(errMsg, reason))
                return@flow
            }

            val finalMsg = buildCachedManualMessage(
                assistantId = assistantId,
                conversationId = conversationId,
                createdAt = assistantCreatedAt,
                matches = matches.take(2),
                prefixNote = if (!isOnline) {
                    "**Offline Cached Manual Mode** *(No network connection)*\n\n"
                } else {
                    "**Local Cached Manual Mode** *(Live AI endpoint not configured)*\n\n"
                }
            )

            // Stream the response in small chunks so the UI renders incrementally
            val fullText = finalMsg.content
            val chunkSize = 48
            var index = 0
            while (index < fullText.length) {
                val end = minOf(index + chunkSize, fullText.length)
                emit(
                    AssistantTurnUpdate.AssistantStreaming(
                        finalMsg.copy(
                            content = fullText.substring(0, end),
                            citations = emptyList(),
                            isStreaming = true
                        )
                    )
                )
                index = end
                if (streamChunkDelayMs > 0L && index < fullText.length) {
                    delay(streamChunkDelayMs)
                }
            }

            chatHistoryDao.insertOrUpdateMessage(finalMsg)
            emit(AssistantTurnUpdate.AssistantCompleted(finalMsg))
        }
    }.flowOn(ioDispatcher)

    private fun buildCachedManualMessage(
        assistantId: String,
        conversationId: String,
        createdAt: Long,
        matches: List<ManualExcerpt>,
        prefixNote: String
    ): ChatMessage {
        val body = buildString {
            append(prefixNote)
            matches.forEachIndexed { idx, excerpt ->
                if (idx > 0) append("\n\n---\n\n")
                append(excerpt.content)
            }
        }
        val citations = matches.map { excerpt ->
            CitationReference(
                id = excerpt.id,
                sourceTitle = excerpt.sourceTitle,
                pageNumber = excerpt.pageNumber
            )
        }
        return ChatMessage(
            id = assistantId,
            conversationId = conversationId,
            role = MessageRole.ASSISTANT,
            content = body,
            citations = citations,
            isStreaming = false,
            isOfflineFallback = true,
            createdAt = createdAt
        )
    }
}
