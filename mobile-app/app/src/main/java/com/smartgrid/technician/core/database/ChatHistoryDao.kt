package com.smartgrid.technician.core.database

import android.content.ContentValues
import android.util.Log
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import com.smartgrid.technician.features.assistant.domain.ChatMessage
import com.smartgrid.technician.features.assistant.domain.CitationReference
import com.smartgrid.technician.features.assistant.domain.ManualExcerpt
import com.smartgrid.technician.features.assistant.domain.MessageRole
import net.sqlcipher.Cursor
import net.sqlcipher.database.SQLiteDatabase

/**
 * Local encrypted database access object for AI assistant conversation history
 * and cached OEM technical manual excerpts.
 */
interface ChatHistoryDao {
    fun insertOrUpdateMessage(message: ChatMessage): Long
    fun getMessagesForConversation(conversationId: String): List<ChatMessage>
    fun clearConversation(conversationId: String): Int

    fun upsertManualExcerpts(excerpts: List<ManualExcerpt>): Int
    fun getManualExcerpt(sourceTitle: String, pageNumber: Int): ManualExcerpt?
    fun getManualExcerptById(id: String): ManualExcerpt?
    fun searchManualExcerpts(query: String): List<ManualExcerpt>
    fun getAllManualExcerpts(): List<ManualExcerpt>
    fun getManualExcerptCount(): Int
}

/**
 * SQLCipher-backed implementation reusing the app's AES-256 encrypted database.
 */
class SqlCipherChatHistoryDao(
    private val localDb: SqlCipherLocalDb,
    private val gson: Gson = Gson()
) : ChatHistoryDao {

    @Volatile
    private var tablesEnsured = false

    companion object {
        private const val TAG = "SqlCipherChatHistoryDao"

        const val TABLE_CHAT_MESSAGES = "chat_messages"
        const val COL_MSG_ID = "id"
        const val COL_MSG_CONV_ID = "conversation_id"
        const val COL_MSG_ROLE = "role"
        const val COL_MSG_CONTENT = "content"
        const val COL_MSG_CITATIONS_JSON = "citations_json"
        const val COL_MSG_OFFLINE_FALLBACK = "is_offline_fallback"
        const val COL_MSG_ERROR = "error_message"
        const val COL_MSG_CREATED_AT = "created_at"

        const val TABLE_MANUAL_EXCERPTS = "cached_manual_excerpts"
        const val COL_MAN_ID = "id"
        const val COL_MAN_TITLE = "source_title"
        const val COL_MAN_PAGE = "page_number"
        const val COL_MAN_SECTION = "section_title"
        const val COL_MAN_CONTENT = "content"
        const val COL_MAN_KEYWORDS = "keywords"
        const val COL_MAN_CACHED_AT = "cached_at"

        private val CITATION_LIST_TYPE = object : TypeToken<List<CitationReference>>() {}.type

        private fun logErr(msg: String, tr: Throwable? = null) {
            try {
                if (tr != null) Log.e(TAG, msg, tr) else Log.e(TAG, msg)
            } catch (_: Throwable) {}
        }
    }

    private inline fun <T> withDb(defaultValue: T, block: (SQLiteDatabase) -> T): T {
        val db = localDb.getEncryptedDatabase() ?: return defaultValue
        return synchronized(localDb) {
            ensureTables(db)
            try {
                block(db)
            } catch (e: Exception) {
                logErr("ChatHistoryDao SQLCipher operation failed: ${e.message}", e)
                defaultValue
            }
        }
    }

    private fun ensureTables(db: SQLiteDatabase) {
        if (tablesEnsured) return
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_CHAT_MESSAGES (
                $COL_MSG_ID TEXT PRIMARY KEY,
                $COL_MSG_CONV_ID TEXT NOT NULL,
                $COL_MSG_ROLE TEXT NOT NULL,
                $COL_MSG_CONTENT TEXT NOT NULL,
                $COL_MSG_CITATIONS_JSON TEXT NOT NULL,
                $COL_MSG_OFFLINE_FALLBACK INTEGER NOT NULL DEFAULT 0,
                $COL_MSG_ERROR TEXT,
                $COL_MSG_CREATED_AT INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_conv ON $TABLE_CHAT_MESSAGES ($COL_MSG_CONV_ID, $COL_MSG_CREATED_AT)"
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_MANUAL_EXCERPTS (
                $COL_MAN_ID TEXT PRIMARY KEY,
                $COL_MAN_TITLE TEXT NOT NULL,
                $COL_MAN_PAGE INTEGER NOT NULL,
                $COL_MAN_SECTION TEXT NOT NULL,
                $COL_MAN_CONTENT TEXT NOT NULL,
                $COL_MAN_KEYWORDS TEXT NOT NULL,
                $COL_MAN_CACHED_AT INTEGER NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_manual_title_page ON $TABLE_MANUAL_EXCERPTS ($COL_MAN_TITLE, $COL_MAN_PAGE)"
        )
        tablesEnsured = true
    }

    override fun insertOrUpdateMessage(message: ChatMessage): Long = withDb(-1L) { db ->
        val values = ContentValues().apply {
            put(COL_MSG_ID, message.id)
            put(COL_MSG_CONV_ID, message.conversationId)
            put(COL_MSG_ROLE, message.role.name)
            put(COL_MSG_CONTENT, message.content)
            put(COL_MSG_CITATIONS_JSON, gson.toJson(message.citations))
            put(COL_MSG_OFFLINE_FALLBACK, if (message.isOfflineFallback) 1 else 0)
            if (message.errorMessage != null) {
                put(COL_MSG_ERROR, message.errorMessage)
            } else {
                putNull(COL_MSG_ERROR)
            }
            put(COL_MSG_CREATED_AT, message.createdAt)
        }
        db.insertWithOnConflict(
            TABLE_CHAT_MESSAGES,
            null,
            values,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    override fun getMessagesForConversation(conversationId: String): List<ChatMessage> =
        withDb(emptyList()) { db ->
            val messages = mutableListOf<ChatMessage>()
            var cursor: Cursor? = null
            try {
                cursor = db.rawQuery(
                    "SELECT * FROM $TABLE_CHAT_MESSAGES WHERE $COL_MSG_CONV_ID = ? ORDER BY $COL_MSG_CREATED_AT ASC",
                    arrayOf(conversationId)
                )
                while (cursor.moveToNext()) {
                    messages.add(readMessage(cursor))
                }
            } finally {
                cursor?.close()
            }
            messages
        }

    override fun clearConversation(conversationId: String): Int = withDb(0) { db ->
        db.delete(
            TABLE_CHAT_MESSAGES,
            "$COL_MSG_CONV_ID = ?",
            arrayOf(conversationId)
        )
    }

    override fun upsertManualExcerpts(excerpts: List<ManualExcerpt>): Int = withDb(0) { db ->
        var count = 0
        db.beginTransaction()
        try {
            for (excerpt in excerpts) {
                val values = ContentValues().apply {
                    put(COL_MAN_ID, excerpt.id)
                    put(COL_MAN_TITLE, excerpt.sourceTitle)
                    put(COL_MAN_PAGE, excerpt.pageNumber)
                    put(COL_MAN_SECTION, excerpt.sectionTitle)
                    put(COL_MAN_CONTENT, excerpt.content)
                    put(COL_MAN_KEYWORDS, excerpt.keywords.joinToString(","))
                    put(COL_MAN_CACHED_AT, excerpt.cachedAt)
                }
                val rowId = db.insertWithOnConflict(
                    TABLE_MANUAL_EXCERPTS,
                    null,
                    values,
                    SQLiteDatabase.CONFLICT_REPLACE
                )
                if (rowId != -1L) count++
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        count
    }

    override fun getManualExcerpt(sourceTitle: String, pageNumber: Int): ManualExcerpt? =
        withDb(null) { db ->
            var cursor: Cursor? = null
            try {
                cursor = db.rawQuery(
                    "SELECT * FROM $TABLE_MANUAL_EXCERPTS WHERE LOWER($COL_MAN_TITLE) = LOWER(?) AND $COL_MAN_PAGE = ? LIMIT 1",
                    arrayOf(sourceTitle, pageNumber.toString())
                )
                if (cursor.moveToFirst()) readExcerpt(cursor) else null
            } finally {
                cursor?.close()
            }
        }

    override fun getManualExcerptById(id: String): ManualExcerpt? = withDb(null) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(
                "SELECT * FROM $TABLE_MANUAL_EXCERPTS WHERE $COL_MAN_ID = ? LIMIT 1",
                arrayOf(id)
            )
            if (cursor.moveToFirst()) readExcerpt(cursor) else null
        } finally {
            cursor?.close()
        }
    }

    override fun searchManualExcerpts(query: String): List<ManualExcerpt> =
        withDb(emptyList()) { db ->
            val trimmed = query.trim().lowercase()
            if (trimmed.isBlank()) return@withDb getAllManualExcerpts()

            val tokens = trimmed.split(Regex("\\s+")).filter { it.length >= 2 }
            val all = mutableListOf<ManualExcerpt>()
            var cursor: Cursor? = null
            try {
                cursor = db.rawQuery("SELECT * FROM $TABLE_MANUAL_EXCERPTS", null)
                while (cursor.moveToNext()) {
                    all.add(readExcerpt(cursor))
                }
            } finally {
                cursor?.close()
            }

            if (tokens.isEmpty()) return@withDb all

            all.map { excerpt ->
                val searchable = "${excerpt.sourceTitle} ${excerpt.sectionTitle} ${excerpt.keywords.joinToString(" ")} ${excerpt.content}".lowercase()
                val score = tokens.count { token -> searchable.contains(token) }
                excerpt to score
            }
                .filter { it.second > 0 }
                .sortedByDescending { it.second }
                .map { it.first }
        }

    override fun getAllManualExcerpts(): List<ManualExcerpt> = withDb(emptyList()) { db ->
        val list = mutableListOf<ManualExcerpt>()
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery(
                "SELECT * FROM $TABLE_MANUAL_EXCERPTS ORDER BY $COL_MAN_TITLE ASC, $COL_MAN_PAGE ASC",
                null
            )
            while (cursor.moveToNext()) {
                list.add(readExcerpt(cursor))
            }
        } finally {
            cursor?.close()
        }
        list
    }

    override fun getManualExcerptCount(): Int = withDb(0) { db ->
        var cursor: Cursor? = null
        try {
            cursor = db.rawQuery("SELECT COUNT(*) FROM $TABLE_MANUAL_EXCERPTS", null)
            if (cursor.moveToFirst()) cursor.getInt(0) else 0
        } finally {
            cursor?.close()
        }
    }

    private fun readMessage(cursor: Cursor): ChatMessage {
        val citationsJson = cursor.getString(cursor.getColumnIndexOrThrow(COL_MSG_CITATIONS_JSON))
        val citations: List<CitationReference> = try {
            gson.fromJson(citationsJson, CITATION_LIST_TYPE) ?: emptyList()
        } catch (_: Exception) {
            emptyList()
        }
        val errIdx = cursor.getColumnIndexOrThrow(COL_MSG_ERROR)
        return ChatMessage(
            id = cursor.getString(cursor.getColumnIndexOrThrow(COL_MSG_ID)),
            conversationId = cursor.getString(cursor.getColumnIndexOrThrow(COL_MSG_CONV_ID)),
            role = MessageRole.valueOf(cursor.getString(cursor.getColumnIndexOrThrow(COL_MSG_ROLE))),
            content = cursor.getString(cursor.getColumnIndexOrThrow(COL_MSG_CONTENT)),
            citations = citations,
            isStreaming = false,
            isOfflineFallback = cursor.getInt(cursor.getColumnIndexOrThrow(COL_MSG_OFFLINE_FALLBACK)) == 1,
            errorMessage = if (cursor.isNull(errIdx)) null else cursor.getString(errIdx),
            createdAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_MSG_CREATED_AT))
        )
    }

    private fun readExcerpt(cursor: Cursor): ManualExcerpt {
        val keywordsRaw = cursor.getString(cursor.getColumnIndexOrThrow(COL_MAN_KEYWORDS))
        return ManualExcerpt(
            id = cursor.getString(cursor.getColumnIndexOrThrow(COL_MAN_ID)),
            sourceTitle = cursor.getString(cursor.getColumnIndexOrThrow(COL_MAN_TITLE)),
            pageNumber = cursor.getInt(cursor.getColumnIndexOrThrow(COL_MAN_PAGE)),
            sectionTitle = cursor.getString(cursor.getColumnIndexOrThrow(COL_MAN_SECTION)),
            content = cursor.getString(cursor.getColumnIndexOrThrow(COL_MAN_CONTENT)),
            keywords = keywordsRaw.split(",").map { it.trim() }.filter { it.isNotEmpty() },
            cachedAt = cursor.getLong(cursor.getColumnIndexOrThrow(COL_MAN_CACHED_AT))
        )
    }
}
