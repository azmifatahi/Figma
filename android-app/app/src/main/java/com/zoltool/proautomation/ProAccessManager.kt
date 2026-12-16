package com.zoltool.proautomation

import android.content.Context
import java.util.Locale

/**
 * Central access gate for all isolated "Smart Automation (Pro)" capabilities.
 *
 * Currently configured with [IS_PRO_ENABLED] = `true` (open beta/testing mode).
 * Flipping [IS_PRO_ENABLED] to `false` in a future release cleanly gates all Pro screens,
 * services, and schedulers behind a verified license/subscription without touching any
 * core ZolTool functionality (Bluetooth SPP, basic macros, overlay, or OTA updates).
 */
object ProAccessManager {
    /**
     * Global open-access development/testing flag.
     * Set to `false` once Play Billing or server-backed license activation is enforced.
     */
    @Volatile
    var IS_PRO_ENABLED: Boolean = true

    private const val PREFS_NAME = "zoltool_pro_access"
    private const val KEY_LICENSE = "license_key"
    private const val KEY_SUBSCRIPTION_ACTIVE = "subscription_active"
    private val LICENSE_PATTERN = Regex("^ZOL-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$")

    enum class Feature {
        LOCAL_AUTOMATION,
        VOICE_COMMANDS,
        SCHEDULED_TASKS,
    }

    enum class AccessState {
        TRIAL_OPEN,
        LICENSED,
        LOCKED,
    }

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun isProEnabled(context: Context? = null): Boolean {
        if (IS_PRO_ENABLED) return true
        if (context == null) return false
        val p = prefs(context)
        if (p.getBoolean(KEY_SUBSCRIPTION_ACTIVE, false)) return true
        return isValidLicenseFormat(p.getString(KEY_LICENSE, "") ?: "")
    }

    fun isFeatureEnabled(context: Context?, @Suppress("UNUSED_PARAMETER") feature: Feature): Boolean {
        return isProEnabled(context)
    }

    /** Controls whether the Pro entry card is shown in MainActivity (always visible so users can unlock later). */
    fun isProEntryVisible(): Boolean = true

    fun getAccessState(context: Context): AccessState {
        val p = prefs(context)
        if (p.getBoolean(KEY_SUBSCRIPTION_ACTIVE, false) || isValidLicenseFormat(p.getString(KEY_LICENSE, "") ?: "")) {
            return AccessState.LICENSED
        }
        return if (IS_PRO_ENABLED) AccessState.TRIAL_OPEN else AccessState.LOCKED
    }

    fun getLicenseKey(context: Context): String = prefs(context).getString(KEY_LICENSE, "") ?: ""

    fun isValidLicenseFormat(key: String): Boolean =
        LICENSE_PATTERN.matches(key.trim().uppercase(Locale.US))

    fun applyLicenseKey(context: Context, key: String): Boolean {
        val normalized = key.trim().uppercase(Locale.US)
        if (!isValidLicenseFormat(normalized)) return false
        prefs(context).edit().putString(KEY_LICENSE, normalized).apply()
        return true
    }

    fun setSubscriptionActive(context: Context, active: Boolean) {
        prefs(context).edit().putBoolean(KEY_SUBSCRIPTION_ACTIVE, active).apply()
    }

    fun clearLicense(context: Context) {
        prefs(context).edit().remove(KEY_LICENSE).remove(KEY_SUBSCRIPTION_ACTIVE).apply()
    }
}

/** Alias preserving the `FeatureGate` name for callers preferring that terminology. */
typealias FeatureGate = ProAccessManager
