package com.zoltool.app

import java.net.URLDecoder
import java.nio.charset.StandardCharsets
import java.util.Locale

/**
 * Validated Bluetooth Classic pairing payload scanned from ZolTool Desktop's QR code.
 *
 * URI format: `zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=4829&name=DESKTOP-XYZ`
 * Strictly offline Bluetooth metadata — never carries IP addresses or TCP/UDP endpoints.
 */
data class QrPairingPayload(
    val mac: String,
    val pin: String,
    val name: String = "",
    val version: Int = 1,
)

object QrPairingParser {
    private const val PREFIX = "zoltool://pair"
    private const val MAX_RAW_CHARS = 512
    private const val MAX_NAME_CHARS = 48
    private val HEX_12_REGEX = Regex("^[0-9A-Fa-f]{12}$")
    private val PIN_REGEX = Regex("^\\d{4,6}$")
    private val WHITESPACE_REGEX = Regex("\\s+")

    fun normalizeMac(raw: String?): String? {
        if (raw.isNullOrBlank()) return null
        val trimmed = raw.trim()
        if (trimmed.length > 24) return null
        val hex = buildString(12) {
            for (ch in trimmed) {
                if (ch != ':' && ch != '-' && !ch.isWhitespace()) {
                    append(ch)
                }
            }
        }
        if (!HEX_12_REGEX.matches(hex)) return null
        val upper = hex.uppercase(Locale.US)
        if (upper == "000000000000") return null
        return buildString(17) {
            for (i in 0 until 12 step 2) {
                if (i > 0) append(':')
                append(upper[i])
                append(upper[i + 1])
            }
        }
    }

    fun sanitizeName(raw: String?, maxChars: Int = MAX_NAME_CHARS): String {
        if (raw.isNullOrBlank()) return ""
        val noCtrl = buildString(raw.length) {
            for (ch in raw) {
                append(if (ch.code >= 32 && ch.code != 0x7F) ch else ' ')
            }
        }
        val collapsed = WHITESPACE_REGEX.replace(noCtrl, " ").trim()
        return if (collapsed.length > maxChars) collapsed.substring(0, maxChars).trim() else collapsed
    }

    fun parse(raw: String?): QrPairingPayload? {
        if (raw.isNullOrBlank()) return null
        val text = raw.trim()
        if (text.length > MAX_RAW_CHARS) return null
        if (!text.regionMatches(0, PREFIX, 0, PREFIX.length, ignoreCase = true)) return null

        val afterPrefix = text.substring(PREFIX.length)
        val queryStart = when {
            afterPrefix.startsWith("?") -> 1
            afterPrefix.startsWith("/?") -> 2
            else -> return null
        }
        val rawQuery = afterPrefix.substring(queryStart).substringBefore('#')
        if (rawQuery.isBlank()) return null

        val params = LinkedHashMap<String, String>()
        for (pair in rawQuery.split('&')) {
            if (pair.isBlank()) continue
            val eqIdx = pair.indexOf('=')
            if (eqIdx <= 0) continue
            val key = decodeComponent(pair.substring(0, eqIdx)).lowercase(Locale.US)
            val value = decodeComponent(pair.substring(eqIdx + 1))
            if (key.isNotEmpty() && value.isNotEmpty()) {
                params[key] = value
            }
        }

        val version = (params["v"]?.trim()?.ifEmpty { "1" } ?: "1").toIntOrNull() ?: return null
        if (version !in 1..99) return null

        val mac = normalizeMac(params["mac"]) ?: return null
        val pin = params["pin"]?.trim() ?: return null
        if (!PIN_REGEX.matches(pin)) return null

        val name = sanitizeName(params["name"])
        return QrPairingPayload(mac = mac, pin = pin, name = name, version = version)
    }

    private fun decodeComponent(raw: String): String {
        return try {
            URLDecoder.decode(raw, StandardCharsets.UTF_8.name())
        } catch (_: IllegalArgumentException) {
            raw
        }
    }
}
