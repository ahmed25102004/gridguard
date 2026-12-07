package com.smartgrid.technician.features.assistant.domain

/**
 * Sender role for a conversational assistant message.
 */
enum class MessageRole {
    USER,
    ASSISTANT
}

/**
 * Reference to a cached OEM manual excerpt displayed as a clickable citation chip.
 */
data class CitationReference(
    val id: String,
    val sourceTitle: String,
    val pageNumber: Int
) {
    val displayLabel: String
        get() = "$sourceTitle, Page $pageNumber"
}

/**
 * Persistent chat message entity stored in SQLCipher-encrypted local history.
 */
data class ChatMessage(
    val id: String,
    val conversationId: String,
    val role: MessageRole,
    val content: String,
    val citations: List<CitationReference> = emptyList(),
    val isStreaming: Boolean = false,
    val isOfflineFallback: Boolean = false,
    val errorMessage: String? = null,
    val createdAt: Long = System.currentTimeMillis()
)

/**
 * Cached technical manual excerpt stored locally in SQLCipher for offline viewing.
 */
data class ManualExcerpt(
    val id: String,
    val sourceTitle: String,
    val pageNumber: Int,
    val sectionTitle: String,
    val content: String,
    val keywords: List<String>,
    val cachedAt: Long = System.currentTimeMillis()
)

/**
 * Streaming events emitted by the assistant remote data source or offline fallback.
 */
sealed class AssistantStreamEvent {
    data class Chunk(val textDelta: String) : AssistantStreamEvent()
    data class Completed(
        val fullText: String,
        val citations: List<CitationReference>,
        val isOfflineFallback: Boolean
    ) : AssistantStreamEvent()
    data class Error(
        val message: String,
        val isTimeout: Boolean = false
    ) : AssistantStreamEvent()
}

/**
 * Predefined quick query action shown in the assistant chat screen.
 */
data class QuickQueryAction(
    val id: String,
    val label: String,
    val query: String
)

object DefaultQuickQueries {
    val actions: List<QuickQueryAction> = listOf(
        QuickQueryAction(
            id = "qq_transformer_temp",
            label = "Explain High Transformer Temp",
            query = "Explain High Transformer Temp"
        ),
        QuickQueryAction(
            id = "qq_sf6_refill",
            label = "SF6 Refill Troubleshooting",
            query = "SF6 Refill Troubleshooting"
        )
    )
}
