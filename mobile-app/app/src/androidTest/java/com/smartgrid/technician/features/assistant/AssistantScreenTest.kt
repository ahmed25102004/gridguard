package com.smartgrid.technician.features.assistant

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import com.smartgrid.technician.features.assistant.citations.CitationChipTags
import com.smartgrid.technician.features.assistant.data.BaselineManualExcerpts
import com.smartgrid.technician.features.assistant.domain.ChatMessage
import com.smartgrid.technician.features.assistant.domain.CitationReference
import com.smartgrid.technician.features.assistant.domain.DefaultQuickQueries
import com.smartgrid.technician.features.assistant.domain.MessageRole
import com.smartgrid.technician.features.assistant.offline.CachedManualViewerContent
import com.smartgrid.technician.features.assistant.offline.CachedManualViewerTags
import com.smartgrid.technician.features.assistant.offline.ManualViewerState
import com.smartgrid.technician.features.assistant.presentation.AiChatScreenContent
import com.smartgrid.technician.features.assistant.presentation.AiChatScreenTags
import com.smartgrid.technician.features.assistant.viewmodel.AiChatUiState
import com.smartgrid.technician.ui.theme.SmartGridTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class AssistantScreenTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    @Test
    fun aiChatScreen_displaysQuickQueries_andTriggersSubmission() {
        var sentInput = false
        var quickQueryId = ""

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                AiChatScreenContent(
                    uiState = AiChatUiState(
                        inputText = "Check transformer oil",
                        isOffline = true
                    ),
                    onInputChanged = {},
                    onSendClick = { sentInput = true },
                    onQuickQueryClick = { quickQueryId = it.id },
                    onCitationClick = {},
                    onDismissManualViewer = {},
                    onClearConversation = {},
                    onBackClick = {}
                )
            }
        }

        composeTestRule.onNodeWithText("Explain High Transformer Temp").assertIsDisplayed()
        composeTestRule.onNodeWithText("SF6 Refill Troubleshooting").assertIsDisplayed()

        composeTestRule.onNodeWithTag(
            AiChatScreenTags.quickQueryTag(DefaultQuickQueries.actions.first().id)
        ).performClick()
        assertEquals(DefaultQuickQueries.actions.first().id, quickQueryId)

        composeTestRule.onNodeWithTag(AiChatScreenTags.SEND_BUTTON).performClick()
        assertEquals(true, sentInput)
    }

    @Test
    fun aiChatScreen_rendersMarkdownAndClickableCitationChips() {
        val citation = CitationReference(
            id = "man_oem_trf_p12",
            sourceTitle = "OEM Power Transformer Manual",
            pageNumber = 12
        )
        var clickedCitation: CitationReference? = null

        val messages = listOf(
            ChatMessage(
                id = "u1",
                conversationId = "c1",
                role = MessageRole.USER,
                content = "Explain High Transformer Temp"
            ),
            ChatMessage(
                id = "a1",
                conversationId = "c1",
                role = MessageRole.ASSISTANT,
                content = """
                    **Safety Warning:** Verify PPE clearance.
                    1. Inspect cooling fans.
                    | Parameter | Alarm |
                    | --- | --- |
                    | Top Oil | 85°C |
                """.trimIndent(),
                citations = listOf(citation),
                isOfflineFallback = true
            )
        )

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = true) {
                AiChatScreenContent(
                    uiState = AiChatUiState(
                        messages = messages,
                        isOffline = true
                    ),
                    onInputChanged = {},
                    onSendClick = {},
                    onQuickQueryClick = {},
                    onCitationClick = { clickedCitation = it },
                    onDismissManualViewer = {},
                    onClearConversation = {},
                    onBackClick = {}
                )
            }
        }

        composeTestRule.onNodeWithText("Top Oil").assertIsDisplayed()
        composeTestRule.onNodeWithText("85°C").assertIsDisplayed()

        composeTestRule.onNodeWithTag(CitationChipTags.chipTag("man_oem_trf_p12"))
            .assertIsDisplayed()
            .performClick()
        assertEquals(citation, clickedCitation)
    }

    @Test
    fun cachedManualViewer_displaysExcerptOffline_andHandlesMissingExcerpt() {
        val excerpt = BaselineManualExcerpts.initialList.first()
        val citation = CitationReference(excerpt.id, excerpt.sourceTitle, excerpt.pageNumber)

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                CachedManualViewerContent(
                    viewerState = ManualViewerState(citation, excerpt),
                    onDismiss = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(CachedManualViewerTags.SOURCE_TITLE).assertIsDisplayed()
        composeTestRule.onNodeWithText("Page 12").assertIsDisplayed()
        composeTestRule.onNodeWithText("High Oil & Winding Temperature Diagnostics").assertIsDisplayed()
    }

    @Test
    fun cachedManualViewer_missingExcerpt_showsUnavailableState() {
        val missingCitation = CitationReference("missing", "Unknown Manual", 99)

        composeTestRule.setContent {
            SmartGridTheme(darkTheme = false) {
                CachedManualViewerContent(
                    viewerState = ManualViewerState(missingCitation, null),
                    onDismiss = {}
                )
            }
        }

        composeTestRule.onNodeWithTag(CachedManualViewerTags.MISSING_STATE).assertIsDisplayed()
        composeTestRule.onNodeWithText("Cached Excerpt Unavailable").assertIsDisplayed()
    }
}
