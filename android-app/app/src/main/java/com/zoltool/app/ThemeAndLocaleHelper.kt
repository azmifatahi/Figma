package com.zoltool.app

import android.app.Activity
import android.content.Context
import android.content.res.Configuration
import android.content.res.Resources
import android.view.ContextThemeWrapper
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.view.WindowInsetsControllerCompat
import java.util.Locale

enum class ThemeMode(val key: String) {
    SYSTEM("system"),
    DARK("dark"),
    LIGHT("light");

    companion object {
        fun fromKey(key: String?): ThemeMode = when (key?.lowercase(Locale.US)) {
            "dark" -> DARK
            "light" -> LIGHT
            else -> SYSTEM
        }
    }
}

object ThemeAndLocaleHelper {
    const val LANG_EN = "en"
    const val LANG_AR = "ar"

    fun getSavedLanguage(context: Context): String {
        val saved = ZolToolPrefs.getLanguage(context)
        if (saved == LANG_AR || saved == LANG_EN) {
            return saved
        }
        val sysLang = Resources.getSystem().configuration.locales.get(0)?.language ?: LANG_EN
        return if (sysLang.equals(LANG_AR, ignoreCase = true)) LANG_AR else LANG_EN
    }

    fun setLanguage(context: Context, lang: String): String {
        val normalized = if (lang == LANG_AR) LANG_AR else LANG_EN
        ZolToolPrefs.setLanguage(context, normalized)
        return normalized
    }

    fun toggleLanguage(context: Context): String {
        val next = if (getSavedLanguage(context) == LANG_AR) LANG_EN else LANG_AR
        return setLanguage(context, next)
    }

    fun isRtl(context: Context): Boolean = getSavedLanguage(context) == LANG_AR

    fun getSavedTheme(context: Context): ThemeMode = ThemeMode.fromKey(ZolToolPrefs.getTheme(context))

    fun setTheme(context: Context, mode: ThemeMode) {
        ZolToolPrefs.setTheme(context, mode.key)
        applyNightMode(mode)
    }

    fun cycleTheme(context: Context): ThemeMode {
        val next = when (getSavedTheme(context)) {
            ThemeMode.SYSTEM -> ThemeMode.DARK
            ThemeMode.DARK -> ThemeMode.LIGHT
            ThemeMode.LIGHT -> ThemeMode.SYSTEM
        }
        setTheme(context, next)
        return next
    }

    fun applyNightMode(mode: ThemeMode) {
        val nightMode = when (mode) {
            ThemeMode.DARK -> AppCompatDelegate.MODE_NIGHT_YES
            ThemeMode.LIGHT -> AppCompatDelegate.MODE_NIGHT_NO
            ThemeMode.SYSTEM -> AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM
        }
        AppCompatDelegate.setDefaultNightMode(nightMode)
    }

    fun isDarkActive(context: Context): Boolean {
        return when (getSavedTheme(context)) {
            ThemeMode.DARK -> true
            ThemeMode.LIGHT -> false
            ThemeMode.SYSTEM -> {
                val sysUiMode = Resources.getSystem().configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
                sysUiMode == Configuration.UI_MODE_NIGHT_YES
            }
        }
    }

    fun wrapActivityContext(base: Context): Context {
        val lang = getSavedLanguage(base)
        val locale = Locale(lang)
        Locale.setDefault(locale)
        val config = Configuration(base.resources.configuration)
        config.setLocale(locale)
        config.setLayoutDirection(locale)
        return base.createConfigurationContext(config)
    }

    fun createOverlayContext(base: Context): Context {
        val lang = getSavedLanguage(base)
        val locale = Locale(lang)
        val isDark = isDarkActive(base)
        val config = Configuration(base.resources.configuration)
        config.setLocale(locale)
        config.setLayoutDirection(locale)
        val nightBit = if (isDark) Configuration.UI_MODE_NIGHT_YES else Configuration.UI_MODE_NIGHT_NO
        config.uiMode = (config.uiMode and Configuration.UI_MODE_NIGHT_MASK.inv()) or nightBit
        val localized = base.createConfigurationContext(config)
        return ContextThemeWrapper(localized, R.style.Theme_ZolTool)
    }

    fun syncSystemBars(activity: Activity) {
        val dark = isDarkActive(activity)
        val controller = WindowInsetsControllerCompat(activity.window, activity.window.decorView)
        controller.isAppearanceLightStatusBars = !dark
        controller.isAppearanceLightNavigationBars = !dark
    }

    fun getThemeToastRes(mode: ThemeMode): Int = when (mode) {
        ThemeMode.SYSTEM -> R.string.theme_system
        ThemeMode.DARK -> R.string.theme_dark
        ThemeMode.LIGHT -> R.string.theme_light
    }
}
