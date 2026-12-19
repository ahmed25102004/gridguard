package com.smartgrid.technician.features.scanner.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.smartgrid.technician.features.assets.data.AssetRepository
import com.smartgrid.technician.features.assets.domain.Asset
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class QrScanUiState(
    val isLookingUp: Boolean = false,
    val lastScannedCode: String? = null,
    val matchedAsset: Asset? = null,
    val errorMessage: String? = null,
    val torchEnabled: Boolean = false
)

class QrScannerViewModel(
    private val assetRepository: AssetRepository
) : ViewModel() {

    private val _uiState = MutableStateFlow(QrScanUiState())
    val uiState: StateFlow<QrScanUiState> = _uiState.asStateFlow()

    fun onQrCodeDetected(rawCode: String) {
        val current = _uiState.value
        val normalized = normalizeQrPayload(rawCode)
        if (normalized.isEmpty()) {
            _uiState.update {
                it.copy(errorMessage = "Invalid or empty QR code detected.")
            }
            return
        }
        if (current.isLookingUp || current.lastScannedCode == normalized) {
            return
        }

        _uiState.update {
            it.copy(
                isLookingUp = true,
                lastScannedCode = normalized,
                matchedAsset = null,
                errorMessage = null
            )
        }

        viewModelScope.launch {
            val bySerial = assetRepository.getAssetBySerialNumber(normalized)
            val resolvedAsset = bySerial.getOrNull()?.asset
                ?: assetRepository.getAssetById(normalized).getOrNull()?.asset

            if (resolvedAsset != null) {
                _uiState.update {
                    it.copy(
                        isLookingUp = false,
                        matchedAsset = resolvedAsset,
                        errorMessage = null
                    )
                }
            } else {
                _uiState.update {
                    it.copy(
                        isLookingUp = false,
                        matchedAsset = null,
                        errorMessage = "No asset record found for QR tag \"$normalized\"."
                    )
                }
            }
        }
    }

    fun toggleTorch() {
        _uiState.update { it.copy(torchEnabled = !it.torchEnabled) }
    }

    fun resetScan() {
        _uiState.update {
            it.copy(
                isLookingUp = false,
                lastScannedCode = null,
                matchedAsset = null,
                errorMessage = null
            )
        }
    }

    companion object {
        fun normalizeQrPayload(raw: String): String {
            val trimmed = raw.trim()
            return when {
                trimmed.startsWith("smartgrid://asset/", ignoreCase = true) ->
                    trimmed.substringAfterLast("/").trim()
                trimmed.startsWith("ASSET:", ignoreCase = true) ->
                    trimmed.substringAfter(":").trim()
                else -> trimmed
            }
        }
    }
}
