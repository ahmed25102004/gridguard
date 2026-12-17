package com.smartgrid.technician.fakes

import com.smartgrid.technician.core.database.ChatHistoryDao
import com.smartgrid.technician.features.assistant.domain.ChatMessage
import com.smartgrid.technician.features.assistant.domain.ManualExcerpt

/**
 * In-memory test double for ChatHistoryDao supporting conversation persistence
 * and offline manual excerpt lookup.
 */
class FakeChatHistoryDao : ChatHistoryDao {

    private val messages = linkedMapOf<String, ChatMessage>()
    private val manuals = linkedMapOf<String, ManualExcerpt>()

    override fun insertOrUpdateMessage(message: ChatMessage): Long {
        messages[message.id] = message
        return 1L
    }

    override fun getMessagesForConversation(conversationId: String): List<ChatMessage> {
        return messages.values
            .filter { it.conversationId == conversationId }
            .sortedBy { it.createdAt }
    }

    override fun clearConversation(conversationId: String): Int {
        val toRemove = messages.values.filter { it.conversationId == conversationId }.map { it.id }
        toRemove.forEach { messages.remove(it) }
        return toRemove.size
    }

    override fun upsertManualExcerpts(excerpts: List<ManualExcerpt>): Int {
        excerpts.forEach { manuals[it.id] = it }
        return excerpts.size
    }

    override fun getManualExcerpt(sourceTitle: String, pageNumber: Int): ManualExcerpt? {
        return manuals.values.firstOrNull {
            it.sourceTitle.equals(sourceTitle, ignoreCase = true) && it.pageNumber == pageNumber
        }
    }

    override fun getManualExcerptById(id: String): ManualExcerpt? = manuals[id]

    override fun searchManualExcerpts(query: String): List<ManualExcerpt> {
        val tokens = query.trim().lowercase().split(Regex("\\s+")).filter { it.length >= 2 }
        if (tokens.isEmpty()) return getAllManualExcerpts()
        return manuals.values.map { excerpt ->
            val searchable = "${excerpt.sourceTitle} ${excerpt.sectionTitle} ${excerpt.keywords.joinToString(" ")} ${excerpt.content}".lowercase()
            val score = tokens.count { token -> searchable.contains(token) }
            excerpt to score
        }
            .filter { it.second > 0 }
            .sortedByDescending { it.second }
            .map { it.first }
    }

    override fun getAllManualExcerpts(): List<ManualExcerpt> {
        return manuals.values.sortedWith(compareBy({ it.sourceTitle }, { it.pageNumber }))
    }

    override fun getManualExcerptCount(): Int = manuals.size
}
