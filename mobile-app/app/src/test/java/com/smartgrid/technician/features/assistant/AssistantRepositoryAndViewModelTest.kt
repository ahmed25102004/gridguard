package com.smartgrid.technician.features.assistant

import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.fakes.FakeChatHistoryDao
import com.smartgrid.technician.fakes.FakeConnectivityObserver
import com.smartgrid.technician.features.assistant.data.BaselineManualExcerpts
import com.smartgrid.technician.features.assistant.domain.AssistantStreamEvent
import com.smartgrid.technician.features.assistant.domain.ChatMessage
import com.smartgrid.technician.features.assistant.domain.CitationReference
import com.smartgrid.technician.features.assistant.domain.DefaultQuickQueries
import com.smartgrid.technician.features.assistant.domain.MessageRole
import com.smartgrid.technician.features.assistant.markdown.MarkdownBlock
import com.smartgrid.technician.features.assistant.markdown.MarkdownParser
import com.smartgrid.technician.features.assistant.repository.AssistantRemoteDataSource
import com.smartgrid.technician.features.assistant.repository.AssistantRepositoryImpl
import com.smartgrid.technician.features.assistant.repository.AssistantTurnUpdate
import com.smartgrid.technician.features.assistant.viewmodel.AiChatViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class AssistantRepositoryAndViewModelTest {

    private val testDispatcher = StandardTestDispatcher()
    private lateinit var fakeDao: FakeChatHistoryDao
    private lateinit var fakeConnectivity: FakeConnectivityObserver

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        fakeDao = FakeChatHistoryDao()
        fakeConnectivity = FakeConnectivityObserver(ConnectivityObserver.Status.UNAVAILABLE)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private fun createRepository(
        remoteDataSource: AssistantRemoteDataSource = UnconfiguredRemote()
    ): AssistantRepositoryImpl {
        return AssistantRepositoryImpl(
            chatHistoryDao = fakeDao,
            remoteDataSource = remoteDataSource,
            connectivityObserver = fakeConnectivity,
            ioDispatcher = testDispatcher,
            streamChunkDelayMs = 0L
        )
    }

    @Test
    fun `markdown parser parses bold, ordered steps, bullets, code, and schematic tables`() {
        val sample = """
            ## High Transformer Temp
            **Safety Warning:** Verify `OTI` gauge.
            1. Check cooling fans.
            - Inspect radiator valves.
            | Parameter | Alarm |
            | --- | --- |
            | Top Oil | 85°C |
        """.trimIndent()

        val blocks = MarkdownParser.parseBlocks(sample)
        assertTrue(blocks.any { it is MarkdownBlock.Heading && it.level == 2 })
        assertTrue(blocks.any { it is MarkdownBlock.Paragraph })
        assertTrue(blocks.any { it is MarkdownBlock.OrderedStep && it.number == 1 })
        assertTrue(blocks.any { it is MarkdownBlock.BulletItem })
        val table = blocks.filterIsInstance<MarkdownBlock.Table>().firstOrNull()
        assertNotNull(table)
        assertEquals(listOf("Parameter", "Alarm"), table!!.headers)
        assertEquals(listOf(listOf("Top Oil", "85°C")), table.rows)

        val inline = MarkdownParser.parseInline("**Bold** and `code`")
        assertFalse(inline.text.contains("**"))
        assertFalse(inline.text.contains("`"))
    }

    @Test
    fun `offline quick query streams cached manual response, persists history, and provides verified citations`() =
        runTest(testDispatcher) {
            val repo = createRepository()
            repo.seedManualExcerptsIfEmpty(BaselineManualExcerpts.initialList)

            val updates = repo.sendQuestion(
                conversationId = "conv_1",
                question = DefaultQuickQueries.actions.first().query
            ).toList()

            assertTrue(updates.any { it is AssistantTurnUpdate.UserMessageSaved })
            assertTrue(updates.any { it is AssistantTurnUpdate.AssistantStreaming })
            val completed = updates.filterIsInstance<AssistantTurnUpdate.AssistantCompleted>().single()

            assertTrue(completed.message.isOfflineFallback)
            assertTrue(completed.message.citations.isNotEmpty())
            assertEquals("OEM Power Transformer Manual", completed.message.citations.first().sourceTitle)
            assertEquals(12, completed.message.citations.first().pageNumber)

            // Verify persisted across reload
            val history = repo.getConversationHistory("conv_1").getOrThrow()
            assertEquals(2, history.size)
            assertEquals(MessageRole.USER, history[0].role)
            assertEquals(MessageRole.ASSISTANT, history[1].role)
        }

    @Test
    fun `empty question emits validation error without persisting`() = runTest(testDispatcher) {
        val repo = createRepository()
        val updates = repo.sendQuestion("conv_1", "   ").toList()

        assertEquals(1, updates.size)
        assertTrue(updates.first() is AssistantTurnUpdate.ValidationError)
        assertTrue(repo.getConversationHistory("conv_1").getOrThrow().isEmpty())
    }

    @Test
    fun `network timeout on configured remote falls back gracefully or reports error`() =
        runTest(testDispatcher) {
            fakeConnectivity.setStatus(ConnectivityObserver.Status.AVAILABLE)
            val timeoutRemote = object : AssistantRemoteDataSource {
                override fun isConfigured(): Boolean = true
                override fun streamQuery(
                    question: String,
                    conversationId: String,
                    history: List<ChatMessage>
                ): Flow<AssistantStreamEvent> = flow {
                    emit(AssistantStreamEvent.Error("Request timed out", isTimeout = true))
                }
            }
            val repo = createRepository(timeoutRemote)

            // With no matching cached manual, emits AssistantFailed cleanly
            val updates = repo.sendQuestion("conv_timeout", "Unrelated query xyz").toList()
            val failed = updates.filterIsInstance<AssistantTurnUpdate.AssistantFailed>().singleOrNull()
            assertNotNull(failed)
            assertEquals("Request timed out", failed!!.error)
        }

    @Test
    fun `AiChatViewModel loads history, opens cached citation, and handles missing citation gracefully`() =
        runTest(testDispatcher) {
            val repo = createRepository()
            repo.seedManualExcerptsIfEmpty(BaselineManualExcerpts.initialList)

            val vm = AiChatViewModel(repo, fakeConnectivity, "conv_vm")
            advanceUntilIdle()

            // Submit SF6 quick query
            vm.submitQuickQuery(DefaultQuickQueries.actions[1])
            advanceUntilIdle()

            val state = vm.uiState.value
            assertFalse(state.isStreaming)
            assertEquals(2, state.messages.size)
            val citation = state.messages.last().citations.first()
            assertEquals("OEM SF6 Circuit Breaker Manual", citation.sourceTitle)
            assertEquals(27, citation.pageNumber)

            // Open valid citation offline
            vm.openCitation(citation)
            advanceUntilIdle()
            assertNotNull(vm.uiState.value.activeManualViewer?.excerpt)
            assertEquals(27, vm.uiState.value.activeManualViewer?.excerpt?.pageNumber)

            // Open missing citation gracefully
            vm.openCitation(CitationReference("missing", "Nonexistent Manual", 99))
            advanceUntilIdle()
            assertNotNull(vm.uiState.value.activeManualViewer)
            assertNull(vm.uiState.value.activeManualViewer?.excerpt)

            vm.closeManualViewer()
            assertNull(vm.uiState.value.activeManualViewer)
        }

    private class UnconfiguredRemote : AssistantRemoteDataSource {
        override fun isConfigured(): Boolean = false
        override fun streamQuery(
            question: String,
            conversationId: String,
            history: List<ChatMessage>
        ): Flow<AssistantStreamEvent> = flow {}
    }
}
