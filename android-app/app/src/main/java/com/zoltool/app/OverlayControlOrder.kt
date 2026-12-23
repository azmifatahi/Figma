package com.zoltool.app

object OverlayControlOrder {
    val default = listOf("prev", "paste", "enter", "mouse", "scroll", "backspace", "next")
    fun parse(raw: String): List<String> {
        val saved = raw.split(',').filter { it in default }.distinct()
        return saved + default.filterNot { it in saved }
    }
    fun move(order: List<String>, key: String, direction: Int): List<String> {
        val result = parse(order.joinToString(",")).toMutableList()
        val from = result.indexOf(key)
        if (from >= 0) {
            val to = (from + direction).coerceIn(0, result.lastIndex)
            if (from != to) result.add(to, result.removeAt(from))
        }
        return result
    }
}
