package com.smartgrid.technician.features.assistant.viewmodel

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.smartgrid.technician.core.network.ConnectivityObserver
import com.smartgrid.technician.features.assistant.domain.ChatMessage
import com.smartgrid.technician.features.assistant.domain.CitationReference
import com.smartgrid.technician.features.assistant.domain.DefaultQuickQueries
import com.smartgrid.technician.features.assistant.domain.QuickQueryAction
import com.smartgrid.technician.features.assistant.offline.ManualViewerState
import com.smartgrid.technician.features.assistant.repository.AssistantRepository
import com.smartgrid.technician.features.assistant.repository.AssistantTurnUpdate
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class AiChatUiState(
    val conversationId: String = DEFAULT_CONVERSATION_ID,
    val messages: List<ChatMessage> = emptyList(),
    val inputText: String = "",
    val quickQueries: List<QuickQueryAction> = DefaultQuickQueries.actions,
    val isLoadingHistory: Boolean = false,
    val isStreaming: Boolean = false,
    val isOffline: Boolean = false,
    val errorMessage: String? = null,
    val activeManualViewer: ManualViewerState? = null
) {
    companion object {
        const val DEFAULT_CONVERSATION_ID = "default_technician_chat"
    }
}

class AiChatViewModel(
    private val assistantRepository: AssistantRepository,
    private val connectivityObserver: ConnectivityObserver,
    private val conversationId: String = AiChatUiState.DEFAULT_CONVERSATION_ID
) : ViewModel() {

    private val _uiState = MutableStateFlow(AiChatUiState(conversationId = conversationId))
    val uiState: StateFlow<AiChatUiState> = _uiState.asStateFlow()

    private var activeStreamJob: Job? = null

    init {
        viewModelScope.launch {
            connectivityObserver.observe().collect { status ->
                _uiState.update {
                    it.copy(isOffline = status != ConnectivityObserver.Status.AVAILABLE)
                }
            }
        }
        loadHistory()
    }

    fun loadHistory() {
        viewModelScope.launch {
            _uiState.update { it.copy(isLoadingHistory = true, errorMessage = null) }
            val result = assistantRepository.getConversationHistory(conversationId)
            result.fold(
                onSuccess = { history ->
                    _uiState.update {
                        it.copy(
                            messages = history,
                            isLoadingHistory = false
                        )
                    }
                },
                onFailure = { error ->
                    _uiState.update {
                        it.copy(
                            isLoadingHistory = false,
                            errorMessage = error.message ?: "Failed to load conversation history."
                        )
                    }
                }
            )
        }
    }

    fun onInputChanged(newText: String) {
        _uiState.update { it.copy(inputText = newText, errorMessage = null) }
    }

    fun sendCurrentInput() {
        sendQuestion(_uiState.value.inputText)
    }

    fun submitQuickQuery(action: QuickQueryAction) {
        sendQuestion(action.query)
    }

    fun sendQuestion(rawQuestion: String) {
        if (_uiState.value.isStreaming) return
        val trimmed = rawQuestion.trim()
        if (trimmed.isEmpty()) {
            _uiState.update { it.copy(errorMessage = "Please enter a technical question.") }
            return
        }

        _uiState.update {
            it.copy(
                inputText = "",
                errorMessage = null,
                isStreaming = true
            )
        }

        activeStreamJob?.cancel()
        activeStreamJob = viewModelScope.launch {
            assistantRepository.sendQuestion(conversationId, trimmed).collect { update ->
                when (update) {
                    is AssistantTurnUpdate.ValidationError -> {
                        _uiState.update {
                            it.copy(isStreaming = false, errorMessage = update.message)
                        }
                    }
                    is AssistantTurnUpdate.UserMessageSaved -> {
                        _uiState.update { state ->
                            state.copy(messages = state.messages + update.message)
                        }
                    }
                    is AssistantTurnUpdate.AssistantStreaming -> {
                        upsertInState(update.message, stillStreaming = true)
                    }
                    is AssistantTurnUpdate.AssistantCompleted -> {
                        upsertInState(update.message, stillStreaming = false)
                    }
                    is AssistantTurnUpdate.AssistantFailed -> {
                        upsertInState(update.message, stillStreaming = false)
                        _uiState.update { it.copy(errorMessage = update.error) }
                    }
                }
            }
        }
    }

    private fun upsertInState(message: ChatMessage, stillStreaming: Boolean) {
        _uiState.update { state ->
            val currentList = state.messages.toMutableList()
            val idx = currentList.indexOfFirst { it.id == message.id }
            if (idx >= 0) {
                currentList[idx] = message
            } else {
                currentList.add(message)
            }
            state.copy(
                messages = currentList,
                isStreaming = stillStreaming
            )
        }
    }

    fun openCitation(citation: CitationReference) {
        viewModelScope.launch {
            val result = assistantRepository.getCachedManualExcerpt(
                sourceTitle = citation.sourceTitle,
                pageNumber = citation.pageNumber
            )
            val excerpt = result.getOrNull()
            _uiState.update {
                it.copy(
                    activeManualViewer = ManualViewerState(
                        requestedCitation = citation,
                        excerpt = excerpt
                    )
                )
            }
        }
    }

    fun closeManualViewer() {
        _uiState.update { it.copy(activeManualViewer = null) }
    }

    fun clearConversation() {
        activeStreamJob?.cancel()
        viewModelScope.launch {
            assistantRepository.clearConversation(conversationId)
            _uiState.update {
                it.copy(
                    messages = emptyList(),
                    isStreaming = false,
                    errorMessage = null
                )
            }
        }
    }

    fun dismissError() {
        _uiState.update { it.copy(errorMessage = null) }
    }
}
