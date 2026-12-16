package com.zoltool.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Receives explicit commit-status callbacks from Android's [android.content.pm.PackageInstaller]
 * session API so in-place APK updates surface user confirmation prompts and exact failure causes
 * (signature mismatch, downgrade, storage, corruption, or user cancellation).
 */
class UpdateInstallReceiver : BroadcastReceiver() {
    companion object {
        const val ACTION_INSTALL_STATUS = "com.zoltool.app.action.INSTALL_STATUS"
        const val EXTRA_VERSION = "extra_update_version"
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION_INSTALL_STATUS) return
        UpdateManager.handleInstallStatus(context.applicationContext, intent)
    }
}
