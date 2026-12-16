package com.zoltool.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class QrPairingParserTest {

    @Test
    fun normalizeMacAcceptsCommonFormats() {
        assertEquals("AA:BB:CC:DD:EE:FF", QrPairingParser.normalizeMac("aa:bb:cc:dd:ee:ff"))
        assertEquals("AA:BB:CC:DD:EE:FF", QrPairingParser.normalizeMac("AA-BB-CC-DD-EE-FF"))
        assertEquals("11:22:33:44:55:66", QrPairingParser.normalizeMac("112233445566"))
        assertNull(QrPairingParser.normalizeMac(""))
        assertNull(QrPairingParser.normalizeMac(null))
        assertNull(QrPairingParser.normalizeMac("00:00:00:00:00:00"))
        assertNull(QrPairingParser.normalizeMac("AA:BB:CC:DD:EE"))
        assertNull(QrPairingParser.normalizeMac("ZZ:BB:CC:DD:EE:FF"))
    }

    @Test
    fun parseValidEnglishAndArabicPayloads() {
        val parsed = QrPairingParser.parse("zoltool://pair?v=1&mac=A4:C3:F0:11:22:33&pin=4829&name=Azmi+Laptop")
        assertNotNull(parsed)
        assertEquals("A4:C3:F0:11:22:33", parsed?.mac)
        assertEquals("4829", parsed?.pin)
        assertEquals("Azmi Laptop", parsed?.name)
        assertEquals(1, parsed?.version)

        val arabic = QrPairingParser.parse(
            "ZOLTOOL://PAIR?v=1&mac=11-22-33-44-55-66&pin=123456&name=%D9%84%D8%A7%D8%A8%D8%AA%D9%88%D8%A8%20%D8%B9%D8%B2%D9%85%D9%8A",
        )
        assertNotNull(arabic)
        assertEquals("11:22:33:44:55:66", arabic?.mac)
        assertEquals("123456", arabic?.pin)
        assertEquals("لابتوب عزمي", arabic?.name)

        // Name omitted is valid.
        val minimal = QrPairingParser.parse("zoltool://pair?mac=aa:bb:cc:dd:ee:ff&pin=0000")
        assertNotNull(minimal)
        assertEquals("", minimal?.name)
        assertEquals(1, minimal?.version)

        // Long names are truncated cleanly.
        val longName = QrPairingParser.parse("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=4829&name=${"X".repeat(120)}")
        assertNotNull(longName)
        assertTrue((longName?.name?.length ?: 0) <= 48)
    }

    @Test
    fun parseRejectsNonZolToolOrMalformedPayloads() {
        assertNull(QrPairingParser.parse(null))
        assertNull(QrPairingParser.parse(""))
        assertNull(QrPairingParser.parse("https://example.com?mac=AA:BB:CC:DD:EE:FF&pin=1234"))
        assertNull(QrPairingParser.parse("WIFI:T:WPA;S:Test;P:secret;;"))
        assertNull(QrPairingParser.parse("zoltool://other?mac=AA:BB:CC:DD:EE:FF&pin=1234"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=1&mac=00:00:00:00:00:00&pin=1234"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=123"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=1234567"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=12ab"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=0&mac=AA:BB:CC:DD:EE:FF&pin=1234"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF"))
        assertNull(QrPairingParser.parse("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=1234&name=${"A".repeat(600)}"))
    }
}
