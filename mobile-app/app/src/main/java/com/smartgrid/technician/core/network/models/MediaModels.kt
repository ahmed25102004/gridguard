package com.smartgrid.technician.core.network.models

import com.google.gson.annotations.SerializedName

data class PresignedUploadRequestDto(
    @SerializedName("work_order_id") val workOrderId: Int,
    @SerializedName("filename") val filename: String,
    @SerializedName("content_type") val contentType: String,
    @SerializedName("file_size") val fileSize: Long
)

data class PresignedUploadResponseDto(
    @SerializedName("file_id") val fileId: String,
    @SerializedName("work_order_id") val workOrderId: Int,
    @SerializedName("file_path") val filePath: String,
    @SerializedName("content_type") val contentType: String,
    @SerializedName("max_file_size") val maxFileSize: Long,
    @SerializedName("upload_url") val uploadUrl: String,
    @SerializedName("expires_in") val expiresIn: Int,
    @SerializedName("required_headers") val requiredHeaders: Map<String, String> = emptyMap()
)

data class WorkOrderAttachmentLinkRequestDto(
    @SerializedName("file_id") val fileId: String,
    @SerializedName("file_path") val filePath: String,
    @SerializedName("original_filename") val originalFilename: String,
    @SerializedName("content_type") val contentType: String,
    @SerializedName("expected_sha256") val expectedSha256: String? = null,
    @SerializedName("description") val description: String? = null
)

data class MediaAttachmentDto(
    @SerializedName("id") val id: Int,
    @SerializedName("file_id") val fileId: String,
    @SerializedName("work_order_id") val workOrderId: Int,
    @SerializedName("original_filename") val originalFilename: String,
    @SerializedName("content_type") val contentType: String,
    @SerializedName("file_path") val filePath: String,
    @SerializedName("thumbnail_path") val thumbnailPath: String? = null,
    @SerializedName("file_size") val fileSize: Long,
    @SerializedName("sha256_checksum") val sha256Checksum: String,
    @SerializedName("description") val description: String? = null,
    @SerializedName("download_url") val downloadUrl: String? = null,
    @SerializedName("thumbnail_url") val thumbnailUrl: String? = null,
    @SerializedName("url_expires_in") val urlExpiresIn: Int? = null
)

data class WorkOrderAttachmentListDto(
    @SerializedName("work_order_id") val workOrderId: Int,
    @SerializedName("total") val total: Int,
    @SerializedName("attachments") val attachments: List<MediaAttachmentDto> = emptyList()
)
