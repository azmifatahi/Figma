package com.zoltool.app

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.progressindicator.LinearProgressIndicator
import com.google.android.material.slider.Slider
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.textfield.TextInputEditText
import com.zoltool.proautomation.GestureRecorderOverlayService
import com.zoltool.proautomation.ProAccessManager
import com.zoltool.proautomation.ProAccessibilityService
import com.zoltool.proautomation.ProAutomationActivity
import com.zoltool.proautomation.VoiceCommandService
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity(), BluetoothBridgeClient.Listener, UpdateManager.Listener {
    private var dashboardSection = 0
    private var pendingDashboardCopy = false


    companion object {
        @Volatile
        private var checkedUpdatesThisSession = false
    }

    private enum class PendingBluetoothAction {
        NONE,
        PICK_DEVICE,
        REFRESH_DEVICES,
        CONNECT,
        QR_PAIR_AND_CONNECT,
    }

    private lateinit var viewStatusDot: View
    private lateinit var tvConnectionStatus: TextView
    private lateinit var tvConnectionError: TextView
    private lateinit var tvSelectedBtDevice: TextView
    private lateinit var tvSelectedBtAddress: TextView
    private lateinit var btnScanQrPair: MaterialButton
    private lateinit var btnSelectBtDevice: MaterialButton
    private lateinit var btnRefreshBtDevices: ImageButton
    private lateinit var etPin: TextInputEditText
    private lateinit var tvSensitivityLabel: TextView
    private lateinit var sliderSensitivity: Slider
    private lateinit var btnConnectToggle: MaterialButton
    private lateinit var btnOverlayToggle: MaterialButton
    private lateinit var layoutActiveMacro: View
    private lateinit var tvActiveMacroLabel: TextView
    private lateinit var cardMacrosEmpty: View
    private lateinit var tvMacrosEmptyTitle: TextView
    private lateinit var tvMacrosEmptyDesc: TextView
    private lateinit var btnAddMacro: MaterialButton
    private lateinit var rvMacros: RecyclerView
    private lateinit var cardUpdateBanner: View
    private lateinit var tvUpdateBanner: TextView
    private lateinit var btnUpdateBannerNow: MaterialButton
    private lateinit var tvVersionInfo: TextView
    private lateinit var tvUpdateStatus: TextView
    private lateinit var progressUpdate: LinearProgressIndicator
    private lateinit var btnInstallUpdate: MaterialButton
    private lateinit var btnCancelUpdate: MaterialButton
    private lateinit var btnCheckUpdates: MaterialButton
    private lateinit var cardProAutomation: View
    private lateinit var tvMainProBadge: TextView
    private lateinit var tvBackupStatus: TextView
    private var availableUpdate: UpdateManager.UpdateInfo? = null
    private var lastShownUpdateError: UpdateManager.UpdateState.Error? = null

    private lateinit var macrosAdapter: MacrosAdapter
    private var macros: MutableList<CustomMacro> = mutableListOf()
    private var pendingBtAction: PendingBluetoothAction = PendingBluetoothAction.NONE
    private var pendingBtConnectPin: String = ""
    private var pendingQrPayload: QrPairingPayload? = null
    private val bondingHandler = Handler(Looper.getMainLooper())
    private var bondStateReceiver: BroadcastReceiver? = null
    private var bondProgressDialog: AlertDialog? = null
    private var bondTimeoutRunnable: Runnable? = null

    private val backgroundPicker = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) {
            Thread {
                val result = runCatching {
                    val tmp = java.io.File(filesDir, "appearance-background.tmp")
                    try {
                        contentResolver.openInputStream(uri).use { input ->
                            requireNotNull(input)
                            tmp.outputStream().use { output ->
                                val buffer = ByteArray(8192); var total = 0L
                                while (true) {
                                    val n = input.read(buffer); if (n < 0) break
                                    total += n; require(total <= 15L * 1024 * 1024)
                                    output.write(buffer, 0, n)
                                }
                            }
                        }
                        val opts = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
                        android.graphics.BitmapFactory.decodeFile(tmp.path, opts)
                        require(opts.outWidth in 1..16000 && opts.outHeight in 1..16000)
                        val target = java.io.File(filesDir, "appearance-background.image")
                        require(tmp.renameTo(target) || run { tmp.copyTo(target, overwrite = true); tmp.delete(); true })
                    } finally { tmp.delete() }
                }
                runOnUiThread {
                    if (!isFinishing && !isDestroyed) {
                        if (result.isSuccess) applyBackgroundImage()
                        Toast.makeText(this, if (result.isSuccess) R.string.settings_background_saved else R.string.settings_background_error, Toast.LENGTH_SHORT).show()
                    }
                }
            }.start()
        }
    }

    private fun applyBackgroundImage() {
        val file = java.io.File(filesDir, "appearance-background.image")
        if (!file.exists()) return
        val options = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
        android.graphics.BitmapFactory.decodeFile(file.path, options)
        var sample = 1
        while (options.outWidth / sample > 2048 || options.outHeight / sample > 2048) sample *= 2
        val bitmap = android.graphics.BitmapFactory.decodeFile(file.path, android.graphics.BitmapFactory.Options().apply { inSampleSize = sample }) ?: return
        val image = android.graphics.drawable.BitmapDrawable(resources, bitmap).apply { gravity = android.view.Gravity.FILL }
        val shade = android.graphics.drawable.ColorDrawable(0x66000000)
        findViewById<View>(R.id.mainScreenRoot).background = android.graphics.drawable.LayerDrawable(arrayOf(image, shade))
    }

    private fun showAppSettings() {
        val items = intArrayOf(R.string.settings_backup_now, R.string.settings_check_updates, R.string.settings_history, R.string.settings_about, R.string.settings_background)
        MaterialAlertDialogBuilder(this).setTitle(R.string.app_settings).setItems(items.map { getString(it) }.toTypedArray()) { _, index ->
            when (index) {
                0 -> runBackupNow()
                1 -> checkForUpdates(silent = false)
                2 -> showReleaseHistory()
                3 -> MaterialAlertDialogBuilder(this).setTitle(R.string.settings_about)
                    .setMessage(getString(R.string.version_info, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)).setPositiveButton(android.R.string.ok, null).show()
                4 -> backgroundPicker.launch("image/*")
            }
        }.setNegativeButton(android.R.string.cancel, null).show()
    }

    private fun showReleaseHistory() {
        val history = runCatching {
            val data = org.json.JSONArray(assets.open("changelog_history.json").bufferedReader().use { it.readText() })
            val language = if (ThemeAndLocaleHelper.isRtl(this)) "ar" else "en"
            (0 until data.length()).joinToString("\n\n") { i ->
                val item = data.getJSONObject(i)
                val details = item.optString(language).ifBlank { item.optString("en") }
                "${item.optString("version")}\n$details"
            }
        }.getOrElse { getString(R.string.settings_history_error) }
        MaterialAlertDialogBuilder(this).setTitle(R.string.settings_history).setMessage(history).setPositiveButton(android.R.string.ok, null).show()
    }

    private val cameraPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            qrScannerLauncher.launch(Intent(this, QrScannerActivity::class.java))
        } else {
            val permanentlyDenied = !ActivityCompat.shouldShowRequestPermissionRationale(this, Manifest.permission.CAMERA)
            val dlg = MaterialAlertDialogBuilder(this)
                .setTitle(R.string.qr_perm_camera_title)
                .setMessage(R.string.qr_err_camera_permission)
                .setNegativeButton(R.string.btn_cancel, null)
            if (permanentlyDenied) {
                dlg.setPositiveButton(R.string.qr_btn_open_settings) { _, _ ->
                    runCatching {
                        startActivity(
                            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")),
                        )
                    }
                }
            }
            dlg.show()
        }
    }

    private val qrScannerLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode != RESULT_OK) return@registerForActivityResult
        val data = result.data ?: return@registerForActivityResult
        val mac = QrPairingParser.normalizeMac(data.getStringExtra(QrScannerActivity.EXTRA_MAC)) ?: return@registerForActivityResult
        val pin = data.getStringExtra(QrScannerActivity.EXTRA_PIN)?.trim().orEmpty()
        val name = QrPairingParser.sanitizeName(data.getStringExtra(QrScannerActivity.EXTRA_NAME))
        if (!BluetoothBridgeClient.isValidPin(pin)) return@registerForActivityResult

        val displayName = name.ifBlank { mac }
        etPin.setText(pin)
        etPin.error = null
        ZolToolPrefs.setPin(this, pin)
        ZolToolPrefs.setBluetoothDevice(this, displayName, mac)
        renderSelectedBluetoothDevice()

        pendingQrPayload = QrPairingPayload(mac = mac, pin = pin, name = displayName)
        ensureBluetoothReady(PendingBluetoothAction.QR_PAIR_AND_CONNECT)
    }

    private val overlayPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) {
        if (Settings.canDrawOverlays(this)) {
            startOverlayWithNotificationCheck()
        }
    }

    private val notificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) {
        FloatingOverlayService.start(this)
        updateOverlayButton(true)
    }

    private val bluetoothPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { _ ->
        val action = pendingBtAction
        pendingBtAction = PendingBluetoothAction.NONE
        if (BluetoothBridgeClient.hasConnectPermission(this)) {
            runBluetoothActionAfterPermission(action)
        } else {
            Toast.makeText(this, R.string.bt_err_permission, Toast.LENGTH_LONG).show()
        }
    }

    private val bluetoothEnableLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) {
        val action = pendingBtAction
        pendingBtAction = PendingBluetoothAction.NONE
        if (BluetoothBridgeClient.isBluetoothEnabled(this)) {
            executeBluetoothAction(action)
        } else {
            Toast.makeText(this, R.string.bt_err_disabled, Toast.LENGTH_SHORT).show()
        }
    }

    private val macroEditorLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) {
        reloadMacros()
    }

    private val exportBackupLauncher = registerForActivityResult(
        ActivityResultContracts.CreateDocument("application/json"),
    ) { uri ->
        if (uri == null) return@registerForActivityResult
        Thread {
            try {
                SmartBackupManager.writeExportToUri(this, uri)
                runOnUiThread {
                    Toast.makeText(this, R.string.toast_backup_exported, Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                runOnUiThread {
                    Toast.makeText(this, getString(R.string.err_backup_failed, e.message ?: ""), Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }

    private val importBackupLauncher = registerForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri == null) return@registerForActivityResult
        Thread {
            try {
                val raw = SmartBackupManager.readUriText(this, uri)
                val (_, preview) = SmartBackupManager.inspectRawText(raw)
                runOnUiThread {
                    if (!isFinishing && !isDestroyed) showImportPreviewDialog(raw, preview)
                }
            } catch (e: Exception) {
                runOnUiThread {
                    if (isFinishing || isDestroyed) return@runOnUiThread
                    MaterialAlertDialogBuilder(this)
                        .setTitle(R.string.dlg_import_title)
                        .setMessage(getString(R.string.err_backup_invalid, e.message ?: ""))
                        .setPositiveButton(R.string.btn_close, null)
                        .show()
                }
            }
        }.start()
    }

    private val overlayStateListener: (Boolean) -> Unit = { running ->
        updateOverlayButton(running)
    }

    private val macroStorageListener: () -> Unit = {
        runOnUiThread { reloadMacros() }
    }

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(ThemeAndLocaleHelper.wrapActivityContext(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeAndLocaleHelper.applyNightMode(ThemeAndLocaleHelper.getSavedTheme(this))
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        ThemeAndLocaleHelper.syncSystemBars(this)

        window.decorView.layoutDirection = if (ThemeAndLocaleHelper.isRtl(this)) {
            View.LAYOUT_DIRECTION_RTL
        } else {
            View.LAYOUT_DIRECTION_LTR
        }

        bindViews()
        applyBackgroundImage()
        findViewById<View>(R.id.btnAppSettings).setOnClickListener { showAppSettings() }
        hydrateSettings()
        setupListeners()
        setupDashboard(savedInstanceState?.getInt("dashboardSection") ?: 0)

        macrosAdapter = MacrosAdapter()
        rvMacros.layoutManager = LinearLayoutManager(this)
        rvMacros.adapter = macrosAdapter
        reloadMacros()

        tvVersionInfo.text = getString(
            R.string.version_info,
            BuildConfig.VERSION_NAME,
            BuildConfig.VERSION_CODE,
        )

        if (!checkedUpdatesThisSession) {
            checkedUpdatesThisSession = true
            UpdateManager.cleanupStaleApks(this)
            checkForUpdates(silent = true)
            runCatching { SmartBackupScheduler.ensureScheduled(this) }
            Thread {
                runCatching {
                    val created = SmartBackupManager.runAutoBackupIfDue(this)
                    if (created != null) {
                        runOnUiThread { refreshBackupStatus() }
                    }
                }
            }.start()
        } else {
            availableUpdate = UpdateManager.latestInfo
            renderUpdateBanner()
        }
    }

    override fun onResume() {
        super.onResume()
        UpdateManager.onActivityResumed(this)
    }

    override fun onPause() {
        UpdateManager.onActivityPaused(this)
        super.onPause()
    }

    override fun onStart() {
        super.onStart()
        BluetoothBridgeClient.addListener(this)
        FloatingOverlayService.addStateListener(overlayStateListener)
        MacroStorage.addListener(macroStorageListener)
        UpdateManager.addListener(this)
        availableUpdate = UpdateManager.latestInfo ?: availableUpdate
        renderUpdateBanner()
        renderSelectedBluetoothDevice()
        if (!BluetoothBridgeClient.lastStatus.isConnected) {
            MacroStorage.clearSession(this)
        } else {
            MacroStorage.purgeLegacyCache(this)
        }
        renderConnectionStatus(BluetoothBridgeClient.lastStatus)
        updateOverlayButton(FloatingOverlayService.isRunning)
        renderMacroStatus(BluetoothBridgeClient.lastMacroStatus)
        reloadMacros()
        refreshProEntryCard()
        refreshBackupStatus()
    }

    override fun onStop() {
        UpdateManager.removeListener(this)
        BluetoothBridgeClient.removeListener(this)
        FloatingOverlayService.removeStateListener(overlayStateListener)
        MacroStorage.removeListener(macroStorageListener)
        super.onStop()
    }

    override fun onDestroy() {
        cleanupBondingState()
        super.onDestroy()
    }

    private fun bindViews() {
        viewStatusDot = findViewById(R.id.viewStatusDot)
        tvConnectionStatus = findViewById(R.id.tvConnectionStatus)
        tvConnectionError = findViewById(R.id.tvConnectionError)
        tvSelectedBtDevice = findViewById(R.id.tvSelectedBtDevice)
        tvSelectedBtAddress = findViewById(R.id.tvSelectedBtAddress)
        btnScanQrPair = findViewById(R.id.btnScanQrPair)
        btnSelectBtDevice = findViewById(R.id.btnSelectBtDevice)
        btnRefreshBtDevices = findViewById(R.id.btnRefreshBtDevices)
        etPin = findViewById(R.id.etPin)
        tvSensitivityLabel = findViewById(R.id.tvSensitivityLabel)
        sliderSensitivity = findViewById(R.id.sliderSensitivity)
        btnConnectToggle = findViewById(R.id.btnConnectToggle)
        btnOverlayToggle = findViewById(R.id.btnOverlayToggle)
        layoutActiveMacro = findViewById(R.id.layoutActiveMacro)
        tvActiveMacroLabel = findViewById(R.id.tvActiveMacroLabel)
        cardMacrosEmpty = findViewById(R.id.cardMacrosEmpty)
        tvMacrosEmptyTitle = findViewById(R.id.tvMacrosEmptyTitle)
        tvMacrosEmptyDesc = findViewById(R.id.tvMacrosEmptyDesc)
        btnAddMacro = findViewById(R.id.btnAddMacro)
        rvMacros = findViewById(R.id.rvMacros)
        cardUpdateBanner = findViewById(R.id.cardUpdateBanner)
        tvUpdateBanner = findViewById(R.id.tvUpdateBanner)
        btnUpdateBannerNow = findViewById(R.id.btnUpdateBannerNow)
        tvVersionInfo = findViewById(R.id.tvVersionInfo)
        tvUpdateStatus = findViewById(R.id.tvUpdateStatus)
        progressUpdate = findViewById(R.id.progressUpdate)
        btnInstallUpdate = findViewById(R.id.btnInstallUpdate)
        btnCancelUpdate = findViewById(R.id.btnCancelUpdate)
        btnCheckUpdates = findViewById(R.id.btnCheckUpdates)
        cardProAutomation = findViewById(R.id.cardProAutomation)
        tvMainProBadge = findViewById(R.id.tvMainProBadge)
        tvBackupStatus = findViewById(R.id.tvBackupStatus)
    }

    private fun hydrateSettings() {
        renderSelectedBluetoothDevice()
        etPin.setText(ZolToolPrefs.getPin(this))
        val sensitivity = ZolToolPrefs.getSensitivity(this)
        val tenths = (sensitivity * 10f).roundToInt().coerceIn(5, 40)
        sliderSensitivity.value = tenths.toFloat()
        sliderSensitivity.setLabelFormatter { v -> String.format(Locale.US, "%.1fx", v / 10f) }
        tvSensitivityLabel.text = getString(R.string.label_sensitivity, tenths / 10f)
    }

    private fun renderSelectedBluetoothDevice() {
        val mac = ZolToolPrefs.getBluetoothAddress(this)
        val name = ZolToolPrefs.getBluetoothName(this)
        if (mac.isBlank()) {
            tvSelectedBtDevice.setText(R.string.bt_no_device_selected)
            tvSelectedBtAddress.visibility = View.GONE
        } else {
            tvSelectedBtDevice.text = name.ifBlank { mac }
            tvSelectedBtAddress.text = mac
            tvSelectedBtAddress.visibility = View.VISIBLE
        }
    }

    private fun exitAppCompletely() {
        runCatching { cleanupBondingState() }
        runCatching { BluetoothBridgeClient.sendStopMacro() }
        runCatching { UpdateManager.cancelDownload() }
        runCatching { FloatingOverlayService.stop(this) }
        runCatching { BluetoothBridgeClient.disconnect() }
        runCatching { ProAccessibilityService.stopPlayback() }
        runCatching { GestureRecorderOverlayService.stop(this) }
        runCatching { VoiceCommandService.stop(this) }
        checkedUpdatesThisSession = false
        finishAndRemoveTask()
        finishAffinity()
    }

    private fun refreshProEntryCard() {
        cardProAutomation.visibility = if (ProAccessManager.isProEntryVisible()) View.VISIBLE else View.GONE
        val badgeRes = when (ProAccessManager.getAccessState(this)) {
            ProAccessManager.AccessState.LICENSED -> R.string.pro_badge_active
            ProAccessManager.AccessState.LOCKED -> R.string.pro_badge_locked
            ProAccessManager.AccessState.TRIAL_OPEN -> R.string.pro_badge_beta
        }
        tvMainProBadge.setText(badgeRes)
    }

    private fun refreshBackupStatus() {
        Thread {
            val entries = runCatching { SmartBackupManager.listBackups(this) }.getOrDefault(emptyList())
            val meta = SmartBackupManager.loadMeta(this)
            val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.getDefault())
            val text = when {
                meta.lastBackupAtMs > 0L -> getString(
                    R.string.backup_status_last,
                    fmt.format(Date(meta.lastBackupAtMs)),
                    getString(SmartBackupManager.reasonLabelRes(meta.lastBackupReason)),
                    entries.size,
                    SmartBackupCore.MAX_BACKUPS,
                )

                entries.isNotEmpty() -> {
                    val newest = entries.first()
                    getString(
                        R.string.backup_status_last,
                        fmt.format(Date(newest.createdAtMs)),
                        getString(SmartBackupManager.reasonLabelRes(newest.reason)),
                        entries.size,
                        SmartBackupCore.MAX_BACKUPS,
                    )
                }

                else -> getString(R.string.backup_status_none)
            }
            runOnUiThread {
                if (!isFinishing && !isDestroyed) {
                    tvBackupStatus.text = text
                }
            }
        }.start()
    }

    private fun runBackupNow() {
        Thread {
            try {
                val created = SmartBackupManager.createBackup(this, reason = SmartBackupCore.REASON_MANUAL)
                runOnUiThread {
                    refreshBackupStatus()
                    Toast.makeText(this, getString(R.string.toast_backup_created, created.name), Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                runOnUiThread {
                    Toast.makeText(this, getString(R.string.err_backup_failed, e.message ?: ""), Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }

    private fun showExportOptionsDialog() {
        val options = arrayOf(
            getString(R.string.backup_export_share),
            getString(R.string.backup_export_save),
        )
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.btn_export_json)
            .setItems(options) { _, which ->
                if (which == 0) {
                    Thread {
                        try {
                            val uri = SmartBackupManager.createShareableExportUri(this)
                            val share = Intent(Intent.ACTION_SEND).apply {
                                type = "application/json"
                                putExtra(Intent.EXTRA_STREAM, uri)
                                putExtra(Intent.EXTRA_SUBJECT, "ZolTools Backup")
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            }
                            runOnUiThread {
                                if (!isFinishing && !isDestroyed) {
                                    runCatching {
                                        startActivity(Intent.createChooser(share, getString(R.string.btn_export_json)))
                                    }
                                }
                            }
                        } catch (e: Exception) {
                            runOnUiThread {
                                Toast.makeText(this, getString(R.string.err_backup_failed, e.message ?: ""), Toast.LENGTH_LONG).show()
                            }
                        }
                    }.start()
                } else {
                    val fileName = SmartBackupCore.formatFileStamp(System.currentTimeMillis())
                        .replace(SmartBackupCore.BACKUP_PREFIX, "zoltool-export-")
                    exportBackupLauncher.launch(fileName)
                }
            }
            .setNegativeButton(R.string.btn_cancel, null)
            .show()
    }

    private fun showRestoreOrImportDialog() {
        Thread {
            val entries = runCatching { SmartBackupManager.listBackups(this) }.getOrDefault(emptyList())
            val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault())
            val labels = entries.map { e ->
                val kb = ((e.sizeBytes + 512L) / 1024L).coerceAtLeast(1L)
                "${e.name}\n${fmt.format(Date(e.createdAtMs))} • ${getString(SmartBackupManager.reasonLabelRes(e.reason))} • ${kb} KB"
            }.toTypedArray()

            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                val builder = MaterialAlertDialogBuilder(this)
                    .setTitle(R.string.dlg_backup_title)
                    .setNeutralButton(R.string.btn_import_file) { _, _ ->
                        importBackupLauncher.launch(arrayOf("application/json", "text/plain", "*/*"))
                    }
                    .setNegativeButton(R.string.btn_close, null)
                if (entries.isEmpty()) {
                    builder.setMessage(R.string.dlg_backup_empty)
                } else {
                    builder.setItems(labels) { _, which ->
                        val chosen = entries[which]
                        Thread {
                            try {
                                val raw = SmartBackupManager.readEntryText(this, chosen)
                                val (_, preview) = SmartBackupManager.inspectRawText(raw)
                                runOnUiThread {
                                    if (!isFinishing && !isDestroyed) showImportPreviewDialog(raw, preview)
                                }
                            } catch (e: Exception) {
                                runOnUiThread {
                                    if (isFinishing || isDestroyed) return@runOnUiThread
                                    MaterialAlertDialogBuilder(this)
                                        .setTitle(R.string.dlg_import_title)
                                        .setMessage(getString(R.string.err_backup_invalid, e.message ?: ""))
                                        .setPositiveButton(R.string.btn_close, null)
                                        .show()
                                }
                            }
                        }.start()
                    }
                }
                builder.show()
            }
        }.start()
    }

    private fun showImportPreviewDialog(rawJson: String, preview: SmartBackupCore.BackupPreview) {
        val pad = (18 * resources.displayMetrics.density).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        val yes = getString(R.string.dlg_import_yes)
        val no = getString(R.string.dlg_import_no)
        val tvSummary = TextView(this).apply {
            text = getString(
                R.string.dlg_import_summary,
                preview.schemaVersion,
                preview.platform,
                preview.appVersion.ifBlank { "?" },
                preview.createdAt.ifBlank { "-" },
                preview.desktopMacroCount,
                preview.phoneMacroCount,
                preview.voiceCommandCount,
                preview.scheduledTaskCount,
                if (preview.hasDesktopSettings) yes else no,
                if (preview.hasAndroidSettings) yes else no,
            )
            textSize = 13f
        }
        box.addView(tvSummary)

        if (preview.checksumValid != null) {
            val tvChk = TextView(this).apply {
                setPadding(0, (8 * resources.displayMetrics.density).toInt(), 0, 0)
                textSize = 12f
                if (preview.checksumValid) {
                    setText(R.string.dlg_import_checksum_ok)
                    setTextColor(ContextCompat.getColor(this@MainActivity, R.color.status_connected))
                } else {
                    setText(R.string.dlg_import_checksum_warn)
                    setTextColor(ContextCompat.getColor(this@MainActivity, R.color.status_connecting))
                }
            }
            box.addView(tvChk)
        }

        val tvSafe = TextView(this).apply {
            setPadding(0, (8 * resources.displayMetrics.density).toInt(), 0, (10 * resources.displayMetrics.density).toInt())
            setText(R.string.dlg_import_safety_note)
            setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_muted))
            textSize = 11.5f
        }
        box.addView(tvSafe)

        val rbMerge = RadioButton(this).apply {
            id = View.generateViewId()
            setText(R.string.dlg_import_mode_merge)
            isChecked = true
        }
        val rbReplace = RadioButton(this).apply {
            id = View.generateViewId()
            setText(R.string.dlg_import_mode_replace)
        }
        val rg = RadioGroup(this).apply {
            addView(rbMerge)
            addView(rbReplace)
        }
        box.addView(rg)

        val chkSettings = CheckBox(this).apply {
            setText(R.string.dlg_import_apply_settings)
            isChecked = preview.hasAndroidSettings
            visibility = if (preview.hasAndroidSettings) View.VISIBLE else View.GONE
        }
        box.addView(chkSettings)

        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.dlg_import_title)
            .setView(ScrollView(this).apply { addView(box) })
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.dlg_import_confirm) { _, _ ->
                val mode = if (rbReplace.isChecked) SmartBackupManager.ImportMode.REPLACE else SmartBackupManager.ImportMode.MERGE
                val applySet = chkSettings.isChecked
                Thread {
                    try {
                        val res = SmartBackupManager.importFromRawText(this, rawJson, mode, applySettings = applySet)
                        if (res.desktopMacrosApplied) {
                            BluetoothBridgeClient.sendSyncMacros(MacroStorage.loadMacros(this), mode = "replace")
                        }
                        runOnUiThread {
                            if (isFinishing || isDestroyed) return@runOnUiThread
                            reloadMacros()
                            hydrateSettings()
                            refreshBackupStatus()
                            val toastMsg = if (res.desktopMacrosSkippedDisconnected) {
                                getString(R.string.toast_backup_imported_no_laptop, res.safetyBackupName)
                            } else {
                                getString(R.string.toast_backup_imported, res.safetyBackupName)
                            }
                            Toast.makeText(
                                this,
                                toastMsg,
                                Toast.LENGTH_LONG,
                            ).show()
                            if (res.settingsApplied) {
                                FloatingOverlayService.refreshIfRunning(this)
                                recreate()
                            }
                        }
                    } catch (e: Exception) {
                        runOnUiThread {
                            Toast.makeText(this, getString(R.string.err_backup_failed, e.message ?: ""), Toast.LENGTH_LONG).show()
                        }
                    }
                }.start()
            }
            .show()
    }

    private fun setupListeners() {
        findViewById<View>(R.id.btnToggleLanguage).setOnClickListener {
            ThemeAndLocaleHelper.toggleLanguage(this)
            FloatingOverlayService.refreshIfRunning(this)
            recreate()
        }

        findViewById<View>(R.id.btnToggleTheme).setOnClickListener {
            val next = ThemeAndLocaleHelper.cycleTheme(this)
            ThemeAndLocaleHelper.syncSystemBars(this)
            FloatingOverlayService.refreshIfRunning(this)
            Toast.makeText(this, ThemeAndLocaleHelper.getThemeToastRes(next), Toast.LENGTH_SHORT).show()
        }

        val onExitClick = View.OnClickListener { exitAppCompletely() }
        findViewById<View>(R.id.btnHeaderExit).setOnClickListener(onExitClick)
        findViewById<View>(R.id.btnExitApp).setOnClickListener(onExitClick)

        val openPro = View.OnClickListener {
            startActivity(Intent(this, ProAutomationActivity::class.java))
        }
        cardProAutomation.setOnClickListener(openPro)
        findViewById<View>(R.id.btnOpenProAutomation).setOnClickListener(openPro)

        findViewById<View>(R.id.btnBackupNow).setOnClickListener { runBackupNow() }
        findViewById<View>(R.id.btnExportJson).setOnClickListener { showExportOptionsDialog() }
        findViewById<View>(R.id.btnRestoreImportJson).setOnClickListener { showRestoreOrImportDialog() }

        btnScanQrPair.setOnClickListener {
            startQrScannerWithPermission()
        }

        btnSelectBtDevice.setOnClickListener {
            ensureBluetoothReady(PendingBluetoothAction.PICK_DEVICE)
        }

        btnRefreshBtDevices.setOnClickListener {
            ensureBluetoothReady(PendingBluetoothAction.REFRESH_DEVICES)
        }

        sliderSensitivity.addOnChangeListener { _, value, _ ->
            val factor = value.roundToInt() / 10f
            tvSensitivityLabel.text = getString(R.string.label_sensitivity, factor)
            ZolToolPrefs.setSensitivity(this, factor)
        }

        btnConnectToggle.setOnClickListener {
            if (BluetoothBridgeClient.lastStatus.isActive) {
                BluetoothBridgeClient.disconnect()
                return@setOnClickListener
            }

            val pin = etPin.text?.toString()?.trim().orEmpty()
            if (!BluetoothBridgeClient.isValidPin(pin)) {
                etPin.error = getString(R.string.err_invalid_pin)
                etPin.requestFocus()
                return@setOnClickListener
            }
            etPin.error = null
            ZolToolPrefs.setPin(this, pin)

            val mac = ZolToolPrefs.getBluetoothAddress(this)
            if (!BluetoothBridgeClient.isValidMac(mac)) {
                Toast.makeText(this, R.string.bt_err_no_device, Toast.LENGTH_SHORT).show()
                ensureBluetoothReady(PendingBluetoothAction.PICK_DEVICE)
                return@setOnClickListener
            }
            pendingBtConnectPin = pin
            ensureBluetoothReady(PendingBluetoothAction.CONNECT)
        }

        findViewById<View>(R.id.btnSyncMacros).setOnClickListener {
            if (!BluetoothBridgeClient.lastStatus.isConnected) {
                Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            if (BluetoothBridgeClient.requestMacros()) {
                Toast.makeText(this, R.string.toast_macros_synced, Toast.LENGTH_SHORT).show()
            }
        }

        btnOverlayToggle.setOnClickListener {
            if (FloatingOverlayService.isRunning) {
                FloatingOverlayService.stop(this)
                updateOverlayButton(false)
            } else {
                savePinQuietly()
                requestOverlayAndStart()
            }
        }

        findViewById<View>(R.id.btnStopActiveMacro).setOnClickListener {
            BluetoothBridgeClient.sendStopMacro()
        }

        btnAddMacro.setOnClickListener {
            if (!ensureMacroSessionEditable()) return@setOnClickListener
            macroEditorLauncher.launch(Intent(this, MacroEditorActivity::class.java))
        }

        btnUpdateBannerNow.setOnClickListener {
            availableUpdate?.let { UpdateManager.showUpdateDialog(this, it) }
        }

        btnInstallUpdate.setOnClickListener {
            availableUpdate?.let { UpdateManager.startDownloadAndInstall(this, it) }
        }

        btnCancelUpdate.setOnClickListener {
            UpdateManager.cancelDownload()
        }

        btnCheckUpdates.setOnClickListener {
            checkForUpdates(silent = false)
        }
    }

    private fun savePinQuietly() {
        val pin = etPin.text?.toString()?.trim().orEmpty()
        if (BluetoothBridgeClient.isValidPin(pin)) {
            ZolToolPrefs.setPin(this, pin)
        }
    }

    private fun ensureBluetoothReady(action: PendingBluetoothAction) {
        if (!BluetoothBridgeClient.isBluetoothSupported(this)) {
            Toast.makeText(this, R.string.bt_err_unsupported, Toast.LENGTH_LONG).show()
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && !BluetoothBridgeClient.hasConnectPermission(this)) {
            pendingBtAction = action
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.bt_perm_title)
                .setMessage(R.string.bt_perm_msg)
                .setPositiveButton(R.string.btn_grant) { _, _ ->
                    bluetoothPermissionLauncher.launch(
                        arrayOf(
                            Manifest.permission.BLUETOOTH_CONNECT,
                            Manifest.permission.BLUETOOTH_SCAN,
                        ),
                    )
                }
                .setNegativeButton(R.string.btn_cancel) { _, _ ->
                    pendingBtAction = PendingBluetoothAction.NONE
                }
                .show()
            return
        }
        runBluetoothActionAfterPermission(action)
    }

    private fun runBluetoothActionAfterPermission(action: PendingBluetoothAction) {
        if (!BluetoothBridgeClient.isBluetoothEnabled(this)) {
            pendingBtAction = action
            try {
                bluetoothEnableLauncher.launch(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE))
            } catch (_: Exception) {
                pendingBtAction = PendingBluetoothAction.NONE
                Toast.makeText(this, R.string.bt_err_disabled, Toast.LENGTH_LONG).show()
            }
            return
        }
        executeBluetoothAction(action)
    }

    private fun executeBluetoothAction(action: PendingBluetoothAction) {
        when (action) {
            PendingBluetoothAction.PICK_DEVICE -> showPairedDevicePicker()
            PendingBluetoothAction.REFRESH_DEVICES -> {
                val devices = BluetoothBridgeClient.getPairedDevices(this)
                val savedMac = ZolToolPrefs.getBluetoothAddress(this)
                val matching = devices.firstOrNull { it.address.equals(savedMac, ignoreCase = true) }
                if (matching != null) {
                    ZolToolPrefs.setBluetoothDevice(this, matching.name, matching.address)
                    renderSelectedBluetoothDevice()
                }
                if (devices.isEmpty()) {
                    Toast.makeText(this, R.string.bt_no_paired_devices, Toast.LENGTH_LONG).show()
                } else {
                    Toast.makeText(this, getString(R.string.bt_devices_refreshed, devices.size), Toast.LENGTH_SHORT).show()
                }
            }
            PendingBluetoothAction.CONNECT -> {
                val mac = ZolToolPrefs.getBluetoothAddress(this)
                val pin = pendingBtConnectPin.ifBlank { etPin.text?.toString()?.trim().orEmpty() }
                pendingBtConnectPin = ""
                if (BluetoothBridgeClient.isValidMac(mac) && BluetoothBridgeClient.isValidPin(pin)) {
                    BluetoothBridgeClient.connect(this, mac, pin)
                }
            }
            PendingBluetoothAction.QR_PAIR_AND_CONNECT -> {
                val payload = pendingQrPayload
                pendingQrPayload = null
                if (payload != null) {
                    pairAndConnectFromQr(payload)
                }
            }
            PendingBluetoothAction.NONE -> Unit
        }
    }

    private fun startQrScannerWithPermission() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            qrScannerLauncher.launch(Intent(this, QrScannerActivity::class.java))
            return
        }
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.qr_perm_camera_title)
            .setMessage(R.string.qr_perm_camera_msg)
            .setPositiveButton(R.string.btn_grant) { _, _ ->
                cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
            }
            .setNegativeButton(R.string.btn_cancel, null)
            .show()
    }

    @SuppressLint("MissingPermission")
    private fun pairAndConnectFromQr(payload: QrPairingPayload) {
        val adapter = BluetoothBridgeClient.getAdapter(this)
        if (adapter == null || !adapter.isEnabled || !BluetoothBridgeClient.hasConnectPermission(this)) {
            Toast.makeText(this, R.string.bt_err_disabled, Toast.LENGTH_LONG).show()
            return
        }

        val paired = BluetoothBridgeClient.getPairedDevices(this)
        val existing = paired.firstOrNull { it.address.equals(payload.mac, ignoreCase = true) }
        val displayName = existing?.name?.ifBlank { null } ?: payload.name.ifBlank { payload.mac }
        ZolToolPrefs.setBluetoothDevice(this, displayName, payload.mac)
        ZolToolPrefs.setPin(this, payload.pin)
        renderSelectedBluetoothDevice()

        if (BluetoothBridgeClient.lastStatus.isActive) {
            BluetoothBridgeClient.disconnect()
        }

        if (existing != null) {
            Toast.makeText(this, getString(R.string.qr_toast_connecting, displayName), Toast.LENGTH_SHORT).show()
            BluetoothBridgeClient.connect(this, payload.mac, payload.pin)
            return
        }

        // First-time laptop pairing: initiate OS Bluetooth Classic bonding and auto-connect once bonded.
        cleanupBondingState()
        val remote = try {
            adapter.getRemoteDevice(payload.mac)
        } catch (_: IllegalArgumentException) {
            showBondFallbackDialog(displayName, payload.pin)
            return
        }

        if (remote.bondState == BluetoothDevice.BOND_BONDED) {
            Toast.makeText(this, getString(R.string.qr_toast_connecting, displayName), Toast.LENGTH_SHORT).show()
            BluetoothBridgeClient.connect(this, payload.mac, payload.pin)
            return
        }

        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (intent?.action != BluetoothDevice.ACTION_BOND_STATE_CHANGED) return
                val dev = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
                } ?: return
                if (!dev.address.equals(payload.mac, ignoreCase = true)) return

                val state = intent.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.ERROR)
                val prevState = intent.getIntExtra(BluetoothDevice.EXTRA_PREVIOUS_BOND_STATE, BluetoothDevice.ERROR)
                if (state == BluetoothDevice.BOND_BONDED) {
                    val resolvedName = runCatching { dev.name }.getOrNull()?.takeIf { it.isNotBlank() } ?: displayName
                    cleanupBondingState()
                    if (isFinishing || isDestroyed) return
                    ZolToolPrefs.setBluetoothDevice(this@MainActivity, resolvedName, payload.mac)
                    renderSelectedBluetoothDevice()
                    Toast.makeText(
                        this@MainActivity,
                        getString(R.string.qr_pairing_success, resolvedName),
                        Toast.LENGTH_SHORT,
                    ).show()
                    BluetoothBridgeClient.connect(this@MainActivity, payload.mac, payload.pin)
                } else if (state == BluetoothDevice.BOND_NONE && prevState == BluetoothDevice.BOND_BONDING) {
                    cleanupBondingState()
                    if (!isFinishing && !isDestroyed) {
                        showBondFallbackDialog(displayName, payload.pin)
                    }
                }
            }
        }
        bondStateReceiver = receiver
        ContextCompat.registerReceiver(
            this,
            receiver,
            IntentFilter(BluetoothDevice.ACTION_BOND_STATE_CHANGED),
            ContextCompat.RECEIVER_EXPORTED,
        )

        val progressBar = LinearProgressIndicator(this).apply {
            visibility = View.GONE
            isIndeterminate = true
            visibility = View.VISIBLE
            val pad = (24 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad / 2, pad, 0)
        }
        bondProgressDialog = MaterialAlertDialogBuilder(this)
            .setTitle(getString(R.string.qr_pairing_title, displayName))
            .setMessage(R.string.qr_pairing_msg)
            .setView(progressBar)
            .setCancelable(false)
            .setNegativeButton(R.string.btn_cancel) { _, _ -> cleanupBondingState() }
            .setNeutralButton(R.string.qr_btn_bt_settings) { _, _ ->
                cleanupBondingState()
                runCatching { startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS)) }
            }
            .show()

        val timeout = Runnable {
            cleanupBondingState()
            if (!isFinishing && !isDestroyed) {
                showBondFallbackDialog(displayName, payload.pin)
            }
        }
        bondTimeoutRunnable = timeout
        bondingHandler.postDelayed(timeout, 45_000L)

        val started = try {
            if (remote.bondState == BluetoothDevice.BOND_BONDING) true else remote.createBond()
        } catch (_: SecurityException) {
            false
        }
        if (!started) {
            cleanupBondingState()
            showBondFallbackDialog(displayName, payload.pin)
        }
    }

    private fun showBondFallbackDialog(displayName: String, pin: String) {
        if (isFinishing || isDestroyed) return
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.qr_pairing_failed_title)
            .setMessage(getString(R.string.qr_pairing_failed_msg, displayName, pin))
            .setPositiveButton(R.string.qr_btn_bt_settings) { _, _ ->
                runCatching { startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS)) }
            }
            .setNegativeButton(R.string.btn_close, null)
            .show()
    }

    private fun cleanupBondingState() {
        bondTimeoutRunnable?.let { bondingHandler.removeCallbacks(it) }
        bondTimeoutRunnable = null
        bondStateReceiver?.let { receiver ->
            runCatching { unregisterReceiver(receiver) }
        }
        bondStateReceiver = null
        bondProgressDialog?.let { dlg ->
            runCatching { if (dlg.isShowing) dlg.dismiss() }
        }
        bondProgressDialog = null
    }

    private fun showPairedDevicePicker() {
        val devices = BluetoothBridgeClient.getPairedDevices(this)
        if (devices.isEmpty()) {
            Toast.makeText(this, R.string.bt_no_paired_devices, Toast.LENGTH_LONG).show()
            return
        }
        val labels = devices.map { "${it.name}\n${it.address}" }.toTypedArray()
        val currentMac = ZolToolPrefs.getBluetoothAddress(this)
        val checkedIndex = devices.indexOfFirst { it.address.equals(currentMac, ignoreCase = true) }
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.bt_dialog_title)
            .setSingleChoiceItems(labels, checkedIndex) { dialog, which ->
                val selected = devices[which]
                ZolToolPrefs.setBluetoothDevice(this, selected.name, selected.address)
                renderSelectedBluetoothDevice()
                dialog.dismiss()
            }
            .setNegativeButton(R.string.btn_cancel, null)
            .show()
    }

    private fun requestOverlayAndStart() {
        if (!Settings.canDrawOverlays(this)) {
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.overlay_perm_title)
                .setMessage(R.string.overlay_perm_msg)
                .setPositiveButton(R.string.btn_grant) { _, _ ->
                    val intent = Intent(
                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:$packageName"),
                    )
                    overlayPermissionLauncher.launch(intent)
                }
                .setNegativeButton(R.string.btn_cancel, null)
                .show()
            return
        }
        startOverlayWithNotificationCheck()
    }

    private fun startOverlayWithNotificationCheck() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                return
            }
        }
        FloatingOverlayService.start(this)
        updateOverlayButton(true)
    }

    private fun updateOverlayButton(running: Boolean) {
        btnOverlayToggle.setText(if (running) R.string.btn_stop_overlay else R.string.btn_start_overlay)
        val colorRes = if (running) R.color.status_error else R.color.color_accent
        btnOverlayToggle.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putInt("dashboardSection", dashboardSection)
        super.onSaveInstanceState(outState)
    }

    /** Manage the same phone-local entries used by the floating keyboard. */
    private fun showPhoneTextShortcuts() {
        val items = KeyboardShortcuts.load(this)
        val options = arrayOf(getString(R.string.text_shortcuts_add)) + items.map { it.label }
        MaterialAlertDialogBuilder(this).setTitle(R.string.text_shortcuts_title)
            .setItems(options) { _, index ->
                if (index == 0 && items.size >= KeyboardShortcuts.MAX_ITEMS) {
                    Toast.makeText(this, R.string.text_shortcuts_full, Toast.LENGTH_SHORT).show()
                } else {
                    editPhoneTextShortcut(if (index == 0) null else items[index - 1])
                }
            }.setNegativeButton(android.R.string.cancel, null).show()
    }

    private fun editPhoneTextShortcut(original: KeyboardShortcut?) {
        val density = resources.displayMetrics.density
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (20 * density).roundToInt()
            setPadding(pad, 0, pad, 0)
        }
        val label = android.widget.EditText(this).apply {
            hint = getString(R.string.text_shortcuts_key)
            setSingleLine(true)
            filters = arrayOf(android.text.InputFilter.LengthFilter(KeyboardShortcuts.MAX_LABEL))
            setText(original?.label.orEmpty())
        }
        val body = android.widget.EditText(this).apply {
            hint = getString(R.string.text_shortcuts_body)
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE or android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            minLines = 3
            maxLines = 8
            filters = arrayOf(android.text.InputFilter.LengthFilter(KeyboardShortcuts.MAX_TEXT))
            setText(original?.text.orEmpty())
        }
        form.addView(label)
        form.addView(body)
        val builder = MaterialAlertDialogBuilder(this)
            .setTitle(if (original == null) R.string.text_shortcuts_add else R.string.text_shortcuts_edit)
            .setView(form).setPositiveButton(android.R.string.ok, null)
            .setNegativeButton(android.R.string.cancel, null)
        if (original != null) builder.setNeutralButton(R.string.text_shortcuts_delete) { _, _ ->
            val entries = KeyboardShortcuts.load(this).toMutableList()
            if (entries.remove(original)) KeyboardShortcuts.save(this, entries)
            showPhoneTextShortcuts()
        }
        val dialog = builder.create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val key = label.text.toString().trim()
                val text = body.text.toString()
                val entries = KeyboardShortcuts.load(this).toMutableList()
                val current = if (original == null) -1 else entries.indexOf(original)
                val duplicate = entries.withIndex().any { it.index != current && it.value.label.equals(key, ignoreCase = true) }
                if (!KeyboardShortcuts.valid(key, text) || duplicate ||
                    (original != null && current < 0) || (original == null && entries.size >= KeyboardShortcuts.MAX_ITEMS)) {
                    Toast.makeText(this, R.string.text_shortcuts_invalid, Toast.LENGTH_SHORT).show()
                } else {
                    if (current >= 0) entries[current] = KeyboardShortcut(key, text)
                    else entries.add(KeyboardShortcut(key, text))
                    KeyboardShortcuts.save(this, entries)
                    dialog.dismiss()
                    showPhoneTextShortcuts()
                }
            }
        }
        dialog.show()
    }

    private fun setupDashboard(initialSection: Int) {
        findViewById<View>(R.id.btnTextShortcuts).setOnClickListener { showPhoneTextShortcuts() }
        val recoverySwitch = findViewById<SwitchMaterial>(R.id.switchSuperRecovery)
        recoverySwitch.setOnCheckedChangeListener { _, checked ->
            if (!BluetoothBridgeClient.sendSetSuperRecovery(checked)) {
                onSuperRecoveryChanged(BluetoothBridgeClient.superRecoveryEnabled)
                Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            } else {
                // The laptop is authoritative; display its acknowledgement before enabling again.
                recoverySwitch.isEnabled = false
            }
        }
        onSuperRecoveryChanged(BluetoothBridgeClient.superRecoveryEnabled)
        val nav = listOf(R.id.navHome, R.id.navControl, R.id.navAutomation, R.id.navSettings)
        nav.forEachIndexed { index, id -> findViewById<View>(id).setOnClickListener { showDashboardSection(index) } }
        findViewById<View>(R.id.btnHomeMacros).setOnClickListener {
            showDashboardSection(2)
            findViewById<View>(R.id.layoutMacrosHeader).post {
                val header = findViewById<View>(R.id.layoutMacrosHeader)
                val scroll = findViewById<androidx.core.widget.NestedScrollView>(R.id.mainScroll)
                val bounds = android.graphics.Rect()
                header.getDrawingRect(bounds)
                scroll.offsetDescendantRectToMyCoords(header, bounds)
                scroll.smoothScrollTo(0, bounds.top)
            }
        }
        findViewById<View>(R.id.btnHomeSuper).setOnClickListener { showDashboardSection(2) }
        fun send(action: () -> Boolean): Boolean {
            val ok = BluetoothBridgeClient.lastStatus.isConnected && action()
            if (!ok) Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            return ok
        }
        findViewById<View>(R.id.cardHomeConnection).setOnClickListener { showDashboardSection(1) }
        findViewById<View>(R.id.btnHomeCopy).setOnClickListener { view ->
            if (pendingDashboardCopy) return@setOnClickListener
            pendingDashboardCopy = send { BluetoothBridgeClient.sendCopySelection(autoDetect = true) }
            if (pendingDashboardCopy) {
                Toast.makeText(this, R.string.overlay_copy_scanning, Toast.LENGTH_SHORT).show()
                view.postDelayed({ pendingDashboardCopy = false }, 15_000L)
            }
        }
        findViewById<View>(R.id.btnHomePaste).setOnClickListener { send { BluetoothBridgeClient.sendPasteText() } }
        findViewById<View>(R.id.btnHomePrev).setOnClickListener { send { BluetoothBridgeClient.sendHotkey(listOf("ctrl", "shift", "tab")) } }
        findViewById<View>(R.id.btnHomeNext).setOnClickListener { send { BluetoothBridgeClient.sendHotkey(listOf("ctrl", "tab")) } }
        showDashboardSection(initialSection.coerceIn(0, 3))
        renderDashboardSuper()
    }

    private fun showDashboardSection(index: Int) {
        dashboardSection = index
        listOf(R.id.sectionHome, R.id.sectionControl, R.id.sectionAutomation, R.id.sectionSettings).forEachIndexed { i, id ->
            findViewById<View>(id).visibility = if (i == index) View.VISIBLE else View.GONE
        }
        listOf(R.id.navHome, R.id.navControl, R.id.navAutomation, R.id.navSettings).forEachIndexed { i, id ->
            findViewById<com.google.android.material.button.MaterialButton>(id).apply {
                isSelected = i == index
                val color = ContextCompat.getColor(this@MainActivity, if (i == index) R.color.dashboard_teal else R.color.text_muted)
                setTextColor(color)
                iconTint = ColorStateList.valueOf(color)
                setTypeface(typeface, if (i == index) android.graphics.Typeface.BOLD else android.graphics.Typeface.NORMAL)
            }
        }
        findViewById<androidx.core.widget.NestedScrollView>(R.id.mainScroll).post {
            findViewById<androidx.core.widget.NestedScrollView>(R.id.mainScroll).scrollTo(0, 0)
        }
    }

    private fun renderDashboardSuper() {
        val container = findViewById<LinearLayout>(R.id.containerMainSuper)
        container.removeAllViews()
        val title = TextView(this).apply {
            text = "Super"
            textSize = 17f
            setTypeface(null, android.graphics.Typeface.BOLD)
            setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
            setPadding(0, 8, 0, 8)
        }
        container.addView(title)
        val buttons = if (BluetoothBridgeClient.lastStatus.isConnected) BluetoothBridgeClient.superButtons else emptyList()
        if (buttons.isEmpty()) container.addView(TextView(this).apply {
            setText(R.string.dashboard_super_empty)
            setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_muted))
            setPadding(0, 0, 0, 12)
        })
        buttons.forEach { item ->
            val button = com.google.android.material.button.MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
                text = item.name
                setOnClickListener {
                    if (!BluetoothBridgeClient.sendRunSuper(item.id)) Toast.makeText(this@MainActivity, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
                }
            }
            container.addView(button, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        }
    }

    override fun onSuperRecoveryChanged(enabled: Boolean?) {
        val control = findViewById<SwitchMaterial>(R.id.switchSuperRecovery) ?: return
        control.setOnCheckedChangeListener(null)
        control.isChecked = enabled == true
        control.isEnabled = enabled != null && BluetoothBridgeClient.lastStatus.isConnected
        control.setOnCheckedChangeListener { _, checked ->
            if (!BluetoothBridgeClient.sendSetSuperRecovery(checked)) {
                onSuperRecoveryChanged(BluetoothBridgeClient.superRecoveryEnabled)
                Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            } else control.isEnabled = false
        }
    }

    override fun onSuperButtonsChanged() { renderDashboardSuper() }

    override fun onPhoneCandidatesDetected(selected: String, candidates: List<BluetoothBridgeClient.CopiedPhoneCandidate>, source: String) {
        if (!pendingDashboardCopy) return
        pendingDashboardCopy = false
        if (candidates.size < 2 || isFinishing || isDestroyed) return
        com.google.android.material.dialog.MaterialAlertDialogBuilder(this)
            .setTitle(R.string.dashboard_copy)
            .setItems(candidates.map { it.phone }.toTypedArray()) { _, index -> BluetoothBridgeClient.sendSelectCopiedPhone(candidates[index]) }
            .setNegativeButton(android.R.string.cancel, null).show()
    }

    override fun onSuperCandidates(promptId: String, candidates: List<BluetoothBridgeClient.CopiedPhoneCandidate>) {
        if (isFinishing || isDestroyed || FloatingOverlayService.isRunning) return
        var responded = false
        com.google.android.material.dialog.MaterialAlertDialogBuilder(this)
            .setTitle(R.string.dashboard_copy)
            .setItems(candidates.map { it.phone }.toTypedArray()) { _, index ->
                responded = true
                BluetoothBridgeClient.sendSuperChoice(promptId, index)
            }
            .setNegativeButton(android.R.string.cancel) { _, _ -> responded = true; BluetoothBridgeClient.sendStopMacro() }
            .setOnCancelListener { if (!responded) BluetoothBridgeClient.sendStopMacro() }
            .show()
    }

    private fun renderConnectionStatus(snapshot: BluetoothBridgeClient.StatusSnapshot) {
        val colorRes: Int
        val label: String
        when (snapshot.state) {
            BluetoothBridgeClient.ConnectionState.CONNECTED -> {
                colorRes = R.color.status_connected
                val target = snapshot.desktopName?.takeIf { it.isNotBlank() }
                    ?: snapshot.peerLabel
                    ?: getString(R.string.app_name)
                label = getString(R.string.status_connected_desktop, target)
            }
            BluetoothBridgeClient.ConnectionState.CONNECTING -> {
                colorRes = R.color.status_connecting
                label = getString(R.string.status_connecting)
            }
            BluetoothBridgeClient.ConnectionState.AUTHENTICATING -> {
                colorRes = R.color.status_connecting
                label = getString(R.string.status_authenticating)
            }
            BluetoothBridgeClient.ConnectionState.AUTH_ERROR -> {
                colorRes = R.color.status_error
                label = if (snapshot.errorMessage == "RATE_LIMITED") {
                    getString(R.string.status_rate_limited)
                } else {
                    getString(R.string.status_auth_error)
                }
            }
            BluetoothBridgeClient.ConnectionState.ERROR -> {
                colorRes = R.color.status_error
                label = getString(R.string.status_error)
            }
            BluetoothBridgeClient.ConnectionState.DISCONNECTED -> {
                colorRes = R.color.status_disconnected
                label = getString(R.string.status_disconnected)
            }
        }

        viewStatusDot.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
        tvConnectionStatus.text = label
        findViewById<TextView>(R.id.tvHomeConnection).text = label
        findViewById<TextView>(R.id.tvHomeConnectionDetail).setText(
            if (snapshot.isConnected) R.string.dashboard_connected_detail else R.string.dashboard_disconnected_detail,
        )
        findViewById<View>(R.id.viewHomeStatusDot).backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
        findViewById<com.google.android.material.card.MaterialCardView>(R.id.cardHomeConnection).strokeColor =
            ContextCompat.getColor(this, if (snapshot.isConnected) R.color.dashboard_teal else R.color.dashboard_outline)

        if (!snapshot.errorMessage.isNullOrBlank() &&
            (snapshot.state == BluetoothBridgeClient.ConnectionState.ERROR ||
                snapshot.state == BluetoothBridgeClient.ConnectionState.AUTH_ERROR)
        ) {
            tvConnectionError.text = when (snapshot.errorMessage) {
                "INVALID_PIN" -> getString(R.string.err_pin_rejected)
                "RATE_LIMITED" -> getString(R.string.status_rate_limited)
                "BT_UNSUPPORTED" -> getString(R.string.bt_err_unsupported)
                "BT_PERMISSION_REQUIRED" -> getString(R.string.bt_err_permission)
                "BT_DISABLED" -> getString(R.string.bt_err_disabled)
                "INVALID_BT_DEVICE" -> getString(R.string.bt_err_no_device)
                "BT_CONNECT_FAILED" -> getString(R.string.bt_err_connect_failed)
                "BT_DISCONNECTED" -> getString(R.string.bt_err_disconnected)
                else -> snapshot.errorMessage
            }
            tvConnectionError.visibility = View.VISIBLE
        } else {
            tvConnectionError.visibility = View.GONE
        }

        btnConnectToggle.setText(if (snapshot.isActive) R.string.btn_disconnect else R.string.btn_connect)
        val btnColor = if (snapshot.isActive) R.color.status_error else R.color.color_primary
        btnConnectToggle.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, btnColor))
    }

    private fun renderMacroStatus(status: MacroExecutionStatus?) {
        if (status != null && status.isRunning) {
            layoutActiveMacro.visibility = View.VISIBLE
            tvActiveMacroLabel.text = if (status.nextDelayMs >= 500L) {
                getString(
                    R.string.macro_running_countdown,
                    status.name,
                    status.stepIndex,
                    status.totalSteps,
                    formatDurationShort(status.nextDelayMs, this),
                )
            } else {
                getString(
                    R.string.macro_running_banner,
                    status.name,
                    status.stepIndex,
                    status.totalSteps,
                )
            }
        } else {
            layoutActiveMacro.visibility = View.GONE
        }
    }

    private fun ensureMacroSessionEditable(): Boolean {
        if (!BluetoothBridgeClient.lastStatus.isConnected) {
            Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            return false
        }
        if (BluetoothBridgeClient.activeSyncedDeviceId() == null) {
            Toast.makeText(this, R.string.toast_macros_syncing_wait, Toast.LENGTH_SHORT).show()
            return false
        }
        return true
    }

    private fun reloadMacros() {
        val connected = BluetoothBridgeClient.lastStatus.isConnected
        val synced = connected && MacroStorage.isSessionSynced
        macros = if (connected) MacroStorage.loadMacros(this) else mutableListOf()
        val showEmpty = macros.isEmpty()
        cardMacrosEmpty.visibility = if (showEmpty) View.VISIBLE else View.GONE
        rvMacros.visibility = if (showEmpty) View.GONE else View.VISIBLE
        btnAddMacro.alpha = if (synced) 1f else 0.55f
        if (showEmpty) {
            when {
                !connected -> {
                    tvMacrosEmptyTitle.setText(R.string.macros_empty_disconnected_title)
                    tvMacrosEmptyDesc.setText(R.string.macros_empty_disconnected_desc)
                }
                !synced -> {
                    tvMacrosEmptyTitle.setText(R.string.macros_syncing_title)
                    tvMacrosEmptyDesc.setText(R.string.macros_syncing_desc)
                }
                else -> {
                    tvMacrosEmptyTitle.setText(R.string.macros_empty_title)
                    tvMacrosEmptyDesc.setText(R.string.macros_empty_desc)
                }
            }
        }
        macrosAdapter.notifyDataSetChanged()
    }

    private fun renderUpdateBanner() {
        val info = availableUpdate?.takeIf { it.isUpdateAvailable }
        val busy = UpdateManager.isBusy()
        if (info != null) {
            cardUpdateBanner.visibility = if (busy) View.GONE else View.VISIBLE
            tvUpdateBanner.text = getString(R.string.update_banner_text, info.version)
            btnUpdateBannerNow.isEnabled = !busy
            btnInstallUpdate.visibility = if (busy) View.GONE else View.VISIBLE
            btnInstallUpdate.text = getString(R.string.update_btn_now_version, info.version)
            btnInstallUpdate.isEnabled = !busy
        } else {
            cardUpdateBanner.visibility = View.GONE
            btnInstallUpdate.visibility = View.GONE
        }
    }

    private fun checkForUpdates(silent: Boolean) {
        if (UpdateManager.isBusy()) return
        if (!silent) {
            btnCheckUpdates.isEnabled = false
            tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.text_muted))
            tvUpdateStatus.setText(R.string.update_checking)
            tvUpdateStatus.visibility = View.VISIBLE
        }
        UpdateManager.checkForUpdates { result ->
            btnCheckUpdates.isEnabled = !UpdateManager.isBusy()
            result.onSuccess { info ->
                if (info.isUpdateAvailable) {
                    availableUpdate = info
                    renderUpdateBanner()
                    tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.color_accent))
                    tvUpdateStatus.text = getString(R.string.update_available_title, info.version)
                    tvUpdateStatus.visibility = View.VISIBLE
                    if (!isFinishing && !isDestroyed) {
                        UpdateManager.showUpdateDialog(this, info)
                    }
                } else {
                    availableUpdate = null
                    renderUpdateBanner()
                    if (!silent) {
                        tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.status_connected))
                        tvUpdateStatus.text = getString(R.string.update_up_to_date, BuildConfig.VERSION_NAME)
                        tvUpdateStatus.visibility = View.VISIBLE
                    }
                }
            }.onFailure { err ->
                if (!silent) {
                    tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.status_error))
                    tvUpdateStatus.text = getString(R.string.update_failed, err.message ?: "network")
                    tvUpdateStatus.visibility = View.VISIBLE
                }
            }
        }
    }

    private fun setUpdateProgressIndeterminate(indeterminate: Boolean, percent: Int = 0) {
        if (indeterminate) {
            if (!progressUpdate.isIndeterminate) {
                progressUpdate.visibility = View.GONE
                progressUpdate.isIndeterminate = true
            }
            progressUpdate.visibility = View.VISIBLE
        } else {
            progressUpdate.visibility = View.VISIBLE
            progressUpdate.setProgressCompat(percent.coerceIn(0, 100), true)
        }
    }

    // UpdateManager.Listener
    override fun onUpdateStateChanged(state: UpdateManager.UpdateState) {
        when (state) {
            is UpdateManager.UpdateState.Idle -> {
                progressUpdate.visibility = View.GONE
                btnCancelUpdate.visibility = View.GONE
                btnCheckUpdates.isEnabled = true
                renderUpdateBanner()
            }

            is UpdateManager.UpdateState.Downloading -> {
                val doneMb = state.bytesRead / (1024.0 * 1024.0)
                if (state.totalBytes > 0L) {
                    val totalMb = state.totalBytes / (1024.0 * 1024.0)
                    setUpdateProgressIndeterminate(false, state.percent)
                    tvUpdateStatus.text = getString(
                        R.string.update_downloading_progress,
                        state.version,
                        doneMb,
                        totalMb,
                        state.percent,
                    )
                } else {
                    setUpdateProgressIndeterminate(true)
                    tvUpdateStatus.text = getString(R.string.update_downloading_bytes_only, state.version, doneMb)
                }
                tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.color_accent))
                tvUpdateStatus.visibility = View.VISIBLE
                btnCancelUpdate.visibility = View.VISIBLE
                btnCancelUpdate.isEnabled = true
                btnCheckUpdates.isEnabled = false
                cardUpdateBanner.visibility = View.GONE
                btnInstallUpdate.visibility = View.GONE
            }

            is UpdateManager.UpdateState.Verifying -> {
                setUpdateProgressIndeterminate(true)
                tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.color_accent))
                tvUpdateStatus.setText(R.string.update_verifying)
                tvUpdateStatus.visibility = View.VISIBLE
                btnCancelUpdate.visibility = View.GONE
                btnCheckUpdates.isEnabled = false
                cardUpdateBanner.visibility = View.GONE
                btnInstallUpdate.visibility = View.GONE
            }

            is UpdateManager.UpdateState.Installing -> {
                setUpdateProgressIndeterminate(true)
                tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.color_accent))
                tvUpdateStatus.text = getString(R.string.update_installing, state.version)
                tvUpdateStatus.visibility = View.VISIBLE
                btnCancelUpdate.visibility = View.GONE
                btnCheckUpdates.isEnabled = false
                cardUpdateBanner.visibility = View.GONE
                btnInstallUpdate.visibility = View.GONE
            }

            is UpdateManager.UpdateState.WaitingPermission -> {
                progressUpdate.visibility = View.GONE
                btnCancelUpdate.visibility = View.GONE
                btnCheckUpdates.isEnabled = true
                tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.status_connecting))
                tvUpdateStatus.setText(R.string.update_waiting_perm)
                tvUpdateStatus.visibility = View.VISIBLE
                renderUpdateBanner()
            }

            is UpdateManager.UpdateState.Cancelled -> {
                progressUpdate.visibility = View.GONE
                btnCancelUpdate.visibility = View.GONE
                btnCheckUpdates.isEnabled = true
                tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.text_muted))
                tvUpdateStatus.setText(R.string.update_cancelled)
                tvUpdateStatus.visibility = View.VISIBLE
                renderUpdateBanner()
            }

            is UpdateManager.UpdateState.Error -> {
                progressUpdate.visibility = View.GONE
                btnCancelUpdate.visibility = View.GONE
                btnCheckUpdates.isEnabled = true
                tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.status_error))
                tvUpdateStatus.text = getString(R.string.update_failed, state.message.lineSequence().firstOrNull() ?: state.message)
                tvUpdateStatus.visibility = View.VISIBLE
                renderUpdateBanner()
                if (lastShownUpdateError !== state && !isFinishing && !isDestroyed) {
                    lastShownUpdateError = state
                    UpdateManager.showErrorDialog(this, state)
                }
            }
        }
    }

    // BluetoothBridgeClient.Listener
    override fun onStatusChanged(snapshot: BluetoothBridgeClient.StatusSnapshot) {
        onSuperRecoveryChanged(BluetoothBridgeClient.superRecoveryEnabled)
        renderConnectionStatus(snapshot)
        renderDashboardSuper()
        reloadMacros()
    }

    override fun onMacroStatus(status: MacroExecutionStatus) {
        renderMacroStatus(status)
    }

    override fun onSelectionCopied(text: String, normalized: Boolean) {
        runCatching {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            val existing = cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.text?.toString()
            if (cm != null && existing != text) {
                cm.setPrimaryClip(ClipData.newPlainText("ZolTools", text))
            }
        }
        Toast.makeText(this, getString(R.string.toast_phone_copied, text), Toast.LENGTH_SHORT).show()
    }

    override fun onMacrosSyncedFromDesktop(count: Int) {
        reloadMacros()
    }

    override fun onCommandResult(command: String, ok: Boolean, message: String?) {
        if (!ok && command == "COPY_SELECTION") pendingDashboardCopy = false
        if (!ok && !message.isNullOrBlank()) {
            Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
        }
    }

    override fun onError(code: String, message: String) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
    }

    private inner class MacrosAdapter : RecyclerView.Adapter<MacrosAdapter.MacroViewHolder>() {

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): MacroViewHolder {
            val view = LayoutInflater.from(parent.context).inflate(R.layout.item_macro, parent, false)
            return MacroViewHolder(view)
        }

        override fun getItemCount(): Int = macros.size

        override fun onBindViewHolder(holder: MacroViewHolder, position: Int) {
            holder.bind(macros[position], position)
        }

        inner class MacroViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
            private val viewColor: View = itemView.findViewById(R.id.viewMacroColor)
            private val tvName: TextView = itemView.findViewById(R.id.tvMacroName)
            private val tvSubtitle: TextView = itemView.findViewById(R.id.tvMacroSubtitle)
            private val switchOverlay: SwitchMaterial = itemView.findViewById(R.id.switchShowOverlay)
            private val btnRun: MaterialButton = itemView.findViewById(R.id.btnRunMacro)
            private val btnUp: ImageButton = itemView.findViewById(R.id.btnMoveMacroUp)
            private val btnDown: ImageButton = itemView.findViewById(R.id.btnMoveMacroDown)
            private val btnDuplicate: ImageButton = itemView.findViewById(R.id.btnDuplicateMacro)
            private val btnEdit: ImageButton = itemView.findViewById(R.id.btnEditMacro)
            private val btnDelete: ImageButton = itemView.findViewById(R.id.btnDeleteMacro)

            fun bind(macro: CustomMacro, position: Int) {
                viewColor.backgroundTintList = ColorStateList.valueOf(macro.parsedColor())
                tvName.text = macro.name
                tvSubtitle.text = if (macro.steps.size <= 1) {
                    val first = macro.steps.firstOrNull()
                    if (first != null) {
                        val labelRes = if (first.type == ActionType.PASTE_TEXT && first.text.isEmpty()) {
                            R.string.act_paste_clipboard
                        } else {
                            first.type.labelRes
                        }
                        getString(labelRes)
                    } else {
                        getString(R.string.macro_subtitle_single)
                    }
                } else {
                    getString(
                        R.string.macro_subtitle_steps,
                        macro.steps.size,
                        formatDurationShort(macro.totalDelayMs(), this@MainActivity),
                    )
                }

                switchOverlay.setOnCheckedChangeListener(null)
                switchOverlay.isChecked = macro.showOnOverlay
                switchOverlay.setOnCheckedChangeListener { _, checked ->
                    if (!ensureMacroSessionEditable()) {
                        switchOverlay.setOnCheckedChangeListener(null)
                        switchOverlay.isChecked = !checked
                        rvMacros.post { reloadMacros() }
                        return@setOnCheckedChangeListener
                    }
                    val updated = MacroStorage.upsertMacro(this@MainActivity, macro.copy(showOnOverlay = checked))
                    BluetoothBridgeClient.sendSyncMacros(updated, mode = "replace")
                }

                btnUp.isEnabled = position > 0
                btnUp.alpha = if (position > 0) 1f else 0.35f
                btnDown.isEnabled = position < macros.lastIndex
                btnDown.alpha = if (position < macros.lastIndex) 1f else 0.35f

                btnRun.setOnClickListener {
                    if (!BluetoothBridgeClient.lastStatus.isConnected) {
                        Toast.makeText(this@MainActivity, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
                        return@setOnClickListener
                    }
                    BluetoothBridgeClient.sendRunMacro(macro)
                }

                btnUp.setOnClickListener {
                    if (!ensureMacroSessionEditable()) return@setOnClickListener
                    val pos = bindingAdapterPosition
                    if (pos > 0) {
                        val updated = MacroStorage.moveMacro(this@MainActivity, pos, pos - 1)
                        BluetoothBridgeClient.sendSyncMacros(updated, mode = "replace")
                    }
                }

                btnDown.setOnClickListener {
                    if (!ensureMacroSessionEditable()) return@setOnClickListener
                    val pos = bindingAdapterPosition
                    if (pos in 0 until macros.lastIndex) {
                        val updated = MacroStorage.moveMacro(this@MainActivity, pos, pos + 1)
                        BluetoothBridgeClient.sendSyncMacros(updated, mode = "replace")
                    }
                }

                btnDuplicate.setOnClickListener {
                    if (!ensureMacroSessionEditable()) return@setOnClickListener
                    val updated = MacroStorage.duplicateMacro(this@MainActivity, macro.id)
                    BluetoothBridgeClient.sendSyncMacros(updated, mode = "replace")
                    Toast.makeText(this@MainActivity, R.string.toast_macro_duplicated, Toast.LENGTH_SHORT).show()
                }

                btnEdit.setOnClickListener {
                    if (!ensureMacroSessionEditable()) return@setOnClickListener
                    val intent = Intent(this@MainActivity, MacroEditorActivity::class.java)
                        .putExtra(MacroEditorActivity.EXTRA_MACRO_ID, macro.id)
                    macroEditorLauncher.launch(intent)
                }

                btnDelete.setOnClickListener {
                    if (!ensureMacroSessionEditable()) return@setOnClickListener
                    val expectedDeviceId = BluetoothBridgeClient.activeSyncedDeviceId() ?: return@setOnClickListener
                    MaterialAlertDialogBuilder(this@MainActivity)
                        .setTitle(R.string.delete_macro_title)
                        .setMessage(getString(R.string.delete_macro_msg, macro.name))
                        .setPositiveButton(R.string.btn_delete) { _, _ ->
                            if (BluetoothBridgeClient.activeSyncedDeviceId() != expectedDeviceId) {
                                Toast.makeText(this@MainActivity, R.string.err_macro_device_changed, Toast.LENGTH_SHORT).show()
                                return@setPositiveButton
                            }
                            val updated = MacroStorage.deleteMacro(this@MainActivity, macro.id)
                            BluetoothBridgeClient.sendSyncMacros(updated, mode = "replace")
                        }
                        .setNegativeButton(R.string.btn_cancel, null)
                        .show()
                }
            }
        }
    }
}
