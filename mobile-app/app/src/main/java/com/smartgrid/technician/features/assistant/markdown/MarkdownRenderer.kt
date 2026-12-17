package com.smartgrid.technician.features.assistant.markdown

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

sealed class MarkdownBlock {
    data class Heading(val level: Int, val text: String) : MarkdownBlock()
    data class Paragraph(val text: String) : MarkdownBlock()
    data class OrderedStep(val number: Int, val text: String) : MarkdownBlock()
    data class BulletItem(val text: String) : MarkdownBlock()
    data class CodeBlock(val code: String) : MarkdownBlock()
    data class Table(val headers: List<String>, val rows: List<List<String>>) : MarkdownBlock()
    data object Divider : MarkdownBlock()
}

object MarkdownParser {

    private val orderedRegex = Regex("^(\\d+)\\.\\s+(.*)$")
    private val bulletRegex = Regex("^[-*]\\s+(.*)$")
    private val tableSeparatorRegex = Regex("^\\|?(\\s*:?-{2,}:?\\s*\\|)+\\s*:?-{2,}:?\\s*\\|?$")

    fun parseBlocks(markdown: String): List<MarkdownBlock> {
        val lines = markdown.replace("\r\n", "\n").lines()
        val blocks = mutableListOf<MarkdownBlock>()
        var i = 0

        while (i < lines.size) {
            val rawLine = lines[i]
            val trimmed = rawLine.trim()

            if (trimmed.isEmpty()) {
                i++
                continue
            }

            // Fenced code block
            if (trimmed.startsWith("```")) {
                val codeLines = mutableListOf<String>()
                i++
                while (i < lines.size && !lines[i].trim().startsWith("```")) {
                    codeLines.add(lines[i])
                    i++
                }
                if (i < lines.size) i++ // consume closing ```
                blocks.add(MarkdownBlock.CodeBlock(codeLines.joinToString("\n")))
                continue
            }

            // Divider
            if (trimmed == "---" || trimmed == "***") {
                blocks.add(MarkdownBlock.Divider)
                i++
                continue
            }

            // Heading
            if (trimmed.startsWith("#")) {
                val level = trimmed.takeWhile { it == '#' }.length.coerceIn(1, 3)
                val title = trimmed.drop(level).trim()
                if (title.isNotEmpty()) {
                    blocks.add(MarkdownBlock.Heading(level, title))
                }
                i++
                continue
            }

            // Table (header + separator + rows)
            if (trimmed.startsWith("|") && i + 1 < lines.size && tableSeparatorRegex.matches(lines[i + 1].trim())) {
                val headers = splitTableRow(trimmed)
                i += 2 // skip header and separator
                val rows = mutableListOf<List<String>>()
                while (i < lines.size && lines[i].trim().startsWith("|")) {
                    rows.add(splitTableRow(lines[i].trim()))
                    i++
                }
                blocks.add(MarkdownBlock.Table(headers, rows))
                continue
            }

            // Ordered list step
            val orderedMatch = orderedRegex.matchEntire(trimmed)
            if (orderedMatch != null) {
                val num = orderedMatch.groupValues[1].toIntOrNull() ?: 1
                val text = orderedMatch.groupValues[2]
                blocks.add(MarkdownBlock.OrderedStep(num, text))
                i++
                continue
            }

            // Unordered list item
            val bulletMatch = bulletRegex.matchEntire(trimmed)
            if (bulletMatch != null) {
                blocks.add(MarkdownBlock.BulletItem(bulletMatch.groupValues[1]))
                i++
                continue
            }

            // Paragraph (collect consecutive non-special lines)
            val paraLines = mutableListOf(trimmed)
            i++
            while (i < lines.size) {
                val next = lines[i].trim()
                if (next.isEmpty() ||
                    next.startsWith("#") ||
                    next.startsWith("```") ||
                    next.startsWith("|") ||
                    next == "---" ||
                    orderedRegex.matches(next) ||
                    bulletRegex.matches(next)
                ) {
                    break
                }
                paraLines.add(next)
                i++
            }
            blocks.add(MarkdownBlock.Paragraph(paraLines.joinToString(" ")))
        }

        return blocks
    }

    private fun splitTableRow(row: String): List<String> {
        return row.trim()
            .removePrefix("|")
            .removeSuffix("|")
            .split("|")
            .map { it.trim() }
    }

    /**
     * Parses inline Markdown (**bold**, *italic*, `code`) into an AnnotatedString
     * without leaving raw Markdown syntax characters.
     */
    fun parseInline(
        text: String,
        codeBg: Color = Color(0x1A1565C0),
        codeFg: Color = Color(0xFF0D47A1)
    ): AnnotatedString {
        return buildAnnotatedString {
            var idx = 0
            while (idx < text.length) {
                when {
                    text.startsWith("**", idx) -> {
                        val end = text.indexOf("**", idx + 2)
                        if (end != -1) {
                            val inner = text.substring(idx + 2, end)
                            pushStyle(SpanStyle(fontWeight = FontWeight.Bold))
                            append(inner)
                            pop()
                            idx = end + 2
                        } else {
                            append("**")
                            idx += 2
                        }
                    }
                    text.startsWith("`", idx) -> {
                        val end = text.indexOf("`", idx + 1)
                        if (end != -1) {
                            val inner = text.substring(idx + 1, end)
                            pushStyle(
                                SpanStyle(
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.SemiBold,
                                    background = codeBg,
                                    color = codeFg
                                )
                            )
                            append(" $inner ")
                            pop()
                            idx = end + 1
                        } else {
                            append("`")
                            idx += 1
                        }
                    }
                    text.startsWith("*", idx) -> {
                        val end = text.indexOf("*", idx + 1)
                        if (end != -1 && end > idx + 1) {
                            val inner = text.substring(idx + 1, end)
                            pushStyle(SpanStyle(fontStyle = FontStyle.Italic))
                            append(inner)
                            pop()
                            idx = end + 1
                        } else {
                            append("*")
                            idx += 1
                        }
                    }
                    else -> {
                        append(text[idx])
                        idx++
                    }
                }
            }
        }
    }
}

/**
 * Custom Jetpack Compose Markdown renderer supporting bold instructions,
 * ordered technical steps, bullet lists, code blocks, and electrical schematic tables.
 */
@Composable
fun MarkdownRenderer(
    markdown: String,
    modifier: Modifier = Modifier,
    textColor: Color = MaterialTheme.colorScheme.onSurface
) {
    val blocks = remember(markdown) { MarkdownParser.parseBlocks(markdown) }
    val codeBg = MaterialTheme.colorScheme.primary.copy(alpha = 0.12f)
    val codeFg = MaterialTheme.colorScheme.primary

    Column(
        modifier = modifier,
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        blocks.forEach { block ->
            when (block) {
                is MarkdownBlock.Heading -> {
                    val style = when (block.level) {
                        1 -> MaterialTheme.typography.titleMedium
                        2 -> MaterialTheme.typography.titleSmall
                        else -> MaterialTheme.typography.labelLarge
                    }
                    Text(
                        text = MarkdownParser.parseInline(block.text, codeBg, codeFg),
                        style = style,
                        fontWeight = FontWeight.Bold,
                        color = textColor,
                        modifier = Modifier.padding(top = 4.dp)
                    )
                }

                is MarkdownBlock.Paragraph -> {
                    Text(
                        text = MarkdownParser.parseInline(block.text, codeBg, codeFg),
                        style = MaterialTheme.typography.bodyMedium,
                        color = textColor
                    )
                }

                is MarkdownBlock.OrderedStep -> {
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.65f),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.Top
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(22.dp)
                                    .clip(CircleShape)
                                    .background(MaterialTheme.colorScheme.primary),
                                contentAlignment = Alignment.Center
                            ) {
                                Text(
                                    text = block.number.toString(),
                                    style = MaterialTheme.typography.labelSmall,
                                    fontWeight = FontWeight.Bold,
                                    color = MaterialTheme.colorScheme.onPrimary
                                )
                            }
                            Spacer(modifier = Modifier.width(10.dp))
                            Text(
                                text = MarkdownParser.parseInline(block.text, codeBg, codeFg),
                                style = MaterialTheme.typography.bodyMedium,
                                color = textColor,
                                modifier = Modifier.weight(1f)
                            )
                        }
                    }
                }

                is MarkdownBlock.BulletItem -> {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(start = 4.dp),
                        verticalAlignment = Alignment.Top
                    ) {
                        Text(
                            text = "•",
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.Bold,
                            color = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.padding(end = 8.dp)
                        )
                        Text(
                            text = MarkdownParser.parseInline(block.text, codeBg, codeFg),
                            style = MaterialTheme.typography.bodyMedium,
                            color = textColor,
                            modifier = Modifier.weight(1f)
                        )
                    }
                }

                is MarkdownBlock.CodeBlock -> {
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = MaterialTheme.colorScheme.surfaceVariant,
                        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text(
                            text = block.code,
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                            color = textColor,
                            modifier = Modifier
                                .horizontalScroll(rememberScrollState())
                                .padding(10.dp)
                        )
                    }
                }

                is MarkdownBlock.Table -> {
                    MarkdownTable(
                        headers = block.headers,
                        rows = block.rows,
                        textColor = textColor
                    )
                }

                MarkdownBlock.Divider -> {
                    HorizontalDivider(
                        modifier = Modifier.padding(vertical = 4.dp),
                        color = MaterialTheme.colorScheme.outline.copy(alpha = 0.45f)
                    )
                }
            }
        }
    }
}

@Composable
private fun MarkdownTable(
    headers: List<String>,
    rows: List<List<String>>,
    textColor: Color
) {
    val borderColor = MaterialTheme.colorScheme.outline.copy(alpha = 0.55f)
    Surface(
        shape = RoundedCornerShape(8.dp),
        border = BorderStroke(1.dp, borderColor),
        color = MaterialTheme.colorScheme.surface,
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.horizontalScroll(rememberScrollState())
        ) {
            // Header row
            Row(
                modifier = Modifier
                    .background(MaterialTheme.colorScheme.primaryContainer)
                    .height(IntrinsicSize.Min)
            ) {
                headers.forEach { header ->
                    Box(
                        modifier = Modifier
                            .widthIn(min = 96.dp, max = 160.dp)
                            .fillMaxHeight()
                            .border(0.5.dp, borderColor)
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                        contentAlignment = Alignment.CenterStart
                    ) {
                        Text(
                            text = header,
                            style = MaterialTheme.typography.labelMedium,
                            fontWeight = FontWeight.Bold,
                            color = MaterialTheme.colorScheme.onPrimaryContainer
                        )
                    }
                }
            }

            // Data rows
            rows.forEachIndexed { rowIdx, row ->
                val rowBg = if (rowIdx % 2 == 1) {
                    MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.35f)
                } else {
                    Color.Transparent
                }
                Row(
                    modifier = Modifier
                        .background(rowBg)
                        .height(IntrinsicSize.Min)
                ) {
                    headers.indices.forEach { colIdx ->
                        val cell = row.getOrElse(colIdx) { "" }
                        Box(
                            modifier = Modifier
                                .widthIn(min = 96.dp, max = 160.dp)
                                .fillMaxHeight()
                                .border(0.5.dp, borderColor)
                                .padding(horizontal = 10.dp, vertical = 7.dp),
                            contentAlignment = Alignment.CenterStart
                        ) {
                            Text(
                                text = MarkdownParser.parseInline(cell),
                                style = MaterialTheme.typography.bodySmall,
                                color = textColor
                            )
                        }
                    }
                }
            }
        }
    }
}
