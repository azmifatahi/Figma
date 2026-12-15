package com.zoltool.app

import android.Manifest
import android.bluetooth.BluetoothAdapter
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageButton
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.button.MaterialButton
import com.google.android.material.button.MaterialButtonToggleGroup
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.slider.Slider
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.textfield.TextInputEditText
import java.util.Locale
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity(), TransportClient.Listener {

    companion object {
        @Volatile
        private var checkedUpdatesThisSession = false
    }

    private enum class PendingBluetoothAction {
        NONE,
        PICK_DEVICE,
        REFRESH_DEVICES,
        CONNECT,
    }

    private lateinit var viewStatusDot: View
    private lateinit var tvConnectionStatus: TextView
    private lateinit var tvConnectionError: TextView
    private lateinit var toggleConnectionMode: MaterialButtonToggleGroup
    private lateinit var layoutWifiConfig: View
    private lateinit var layoutBluetoothConfig: View
    private lateinit var etBridgeUrl: TextInputEditText
    private lateinit var tvSelectedBtDevice: TextView
    private lateinit var tvSelectedBtAddress: TextView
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
    private lateinit var rvMacros: RecyclerView
    private lateinit var tvVersionInfo: TextView
    private lateinit var tvUpdateStatus: TextView
    private lateinit var btnCheckUpdates: MaterialButton

    private lateinit var macrosAdapter: MacrosAdapter
    private var macros: MutableList<CustomMacro> = mutableListOf()
    private var pendingBtAction: PendingBluetoothAction = PendingBluetoothAction.NONE
    private var pendingBtConnectPin: String = ""
    private var updatingModeToggle: Boolean = false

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
        // Proceed starting the overlay regardless so core functionality isn't blocked.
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
        ActiveTransport.ensureInitialized(this)

        window.decorView.layoutDirection = if (ThemeAndLocaleHelper.isRtl(this)) {
            View.LAYOUT_DIRECTION_RTL
        } else {
            View.LAYOUT_DIRECTION_LTR
        }

        bindViews()
        hydrateSettings()
        setupListeners()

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
            checkForUpdates(silent = true)
        }
    }

    override fun onStart() {
        super.onStart()
        ActiveTransport.ensureInitialized(this)
        ActiveTransport.addListener(this)
        FloatingOverlayService.addStateListener(overlayStateListener)
        MacroStorage.addListener(macroStorageListener)
        renderSelectedBluetoothDevice()
        renderConnectionStatus(ActiveTransport.lastStatus)
        updateOverlayButton(FloatingOverlayService.isRunning)
        renderMacroStatus(ActiveTransport.lastMacroStatus)
        reloadMacros()
    }

    override fun onStop() {
        ActiveTransport.removeListener(this)
        FloatingOverlayService.removeStateListener(overlayStateListener)
        MacroStorage.removeListener(macroStorageListener)
        super.onStop()
    }

    private fun bindViews() {
        viewStatusDot = findViewById(R.id.viewStatusDot)
        tvConnectionStatus = findViewById(R.id.tvConnectionStatus)
        tvConnectionError = findViewById(R.id.tvConnectionError)
        toggleConnectionMode = findViewById(R.id.toggleConnectionMode)
        layoutWifiConfig = findViewById(R.id.layoutWifiConfig)
        layoutBluetoothConfig = findViewById(R.id.layoutBluetoothConfig)
        etBridgeUrl = findViewById(R.id.etBridgeUrl)
        tvSelectedBtDevice = findViewById(R.id.tvSelectedBtDevice)
        tvSelectedBtAddress = findViewById(R.id.tvSelectedBtAddress)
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
        rvMacros = findViewById(R.id.rvMacros)
        tvVersionInfo = findViewById(R.id.tvVersionInfo)
        tvUpdateStatus = findViewById(R.id.tvUpdateStatus)
        btnCheckUpdates = findViewById(R.id.btnCheckUpdates)
    }

    private fun hydrateSettings() {
        val savedMode = ZolToolPrefs.getConnectionMode(this)
        updatingModeToggle = true
        toggleConnectionMode.check(
            if (savedMode == ConnectionMode.BLUETOOTH) R.id.btnModeBluetooth else R.id.btnModeWifi,
        )
        updatingModeToggle = false
        applyConnectionModeVisibility(savedMode)
        renderSelectedBluetoothDevice()

        etBridgeUrl.setText(ZolToolPrefs.getBridgeUrl(this))
        etPin.setText(ZolToolPrefs.getPin(this))
        val sensitivity = ZolToolPrefs.getSensitivity(this)
        val tenths = (sensitivity * 10f).roundToInt().coerceIn(5, 40)
        sliderSensitivity.value = tenths.toFloat()
        sliderSensitivity.setLabelFormatter { v -> String.format(Locale.US, "%.1fx", v / 10f) }
        tvSensitivityLabel.text = getString(R.string.label_sensitivity, tenths / 10f)
    }

    private fun applyConnectionModeVisibility(mode: ConnectionMode) {
        val isBt = mode == ConnectionMode.BLUETOOTH
        layoutWifiConfig.visibility = if (isBt) View.GONE else View.VISIBLE
        layoutBluetoothConfig.visibility = if (isBt) View.VISIBLE else View.GONE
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

        toggleConnectionMode.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked || updatingModeToggle) return@addOnButtonCheckedListener
            val nextMode = if (checkedId == R.id.btnModeBluetooth) {
                ConnectionMode.BLUETOOTH
            } else {
                ConnectionMode.WIFI
            }
            saveConnectionInputsQuietly()
            ActiveTransport.setMode(this, nextMode, disconnectPrevious = true)
            applyConnectionModeVisibility(nextMode)
            renderConnectionStatus(ActiveTransport.lastStatus)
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
            if (ActiveTransport.lastStatus.isActive) {
                ActiveTransport.disconnect()
                return@setOnClickListener
            }

            val pin = etPin.text?.toString()?.trim().orEmpty()
            if (!TransportProtocol.isValidPin(pin)) {
                etPin.error = getString(R.string.err_invalid_pin)
                etPin.requestFocus()
                return@setOnClickListener
            }
            etPin.error = null
            ZolToolPrefs.setPin(this, pin)

            when (ActiveTransport.mode) {
                ConnectionMode.WIFI -> {
                    val url = etBridgeUrl.text?.toString()?.trim().orEmpty()
                    if (!TransportProtocol.isValidUrl(url)) {
                        etBridgeUrl.error = getString(R.string.err_invalid_url)
                        etBridgeUrl.requestFocus()
                        return@setOnClickListener
                    }
                    etBridgeUrl.error = null
                    ZolToolPrefs.setBridgeUrl(this, url)
                    ActiveTransport.connect(this, url, pin)
                }

                ConnectionMode.BLUETOOTH -> {
                    val mac = ZolToolPrefs.getBluetoothAddress(this)
                    if (!TransportProtocol.isValidMac(mac)) {
                        Toast.makeText(this, R.string.bt_err_no_device, Toast.LENGTH_SHORT).show()
                        ensureBluetoothReady(PendingBluetoothAction.PICK_DEVICE)
                        return@setOnClickListener
                    }
                    pendingBtConnectPin = pin
                    ensureBluetoothReady(PendingBluetoothAction.CONNECT)
                }
            }
        }

        findViewById<View>(R.id.btnSyncMacros).setOnClickListener {
            if (!ActiveTransport.lastStatus.isPairedWithExtension) {
                Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            if (ActiveTransport.sendSyncMacros(MacroStorage.loadMacros(this))) {
                Toast.makeText(this, R.string.toast_macros_synced, Toast.LENGTH_SHORT).show()
            }
        }

        btnOverlayToggle.setOnClickListener {
            if (FloatingOverlayService.isRunning) {
                FloatingOverlayService.stop(this)
                updateOverlayButton(false)
            } else {
                saveConnectionInputsQuietly()
                requestOverlayAndStart()
            }
        }

        findViewById<View>(R.id.btnStopActiveMacro).setOnClickListener {
            ActiveTransport.sendStopMacro()
        }

        findViewById<View>(R.id.btnAddMacro).setOnClickListener {
            macroEditorLauncher.launch(Intent(this, MacroEditorActivity::class.java))
        }

        btnCheckUpdates.setOnClickListener {
            checkForUpdates(silent = false)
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
                if (TransportProtocol.isValidMac(mac) && TransportProtocol.isValidPin(pin)) {
                    ActiveTransport.connect(this, mac, pin)
                }
            }
            PendingBluetoothAction.NONE -> Unit
        }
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

    private fun saveConnectionInputsQuietly() {
        val url = etBridgeUrl.text?.toString()?.trim().orEmpty()
        val pin = etPin.text?.toString()?.trim().orEmpty()
        if (TransportProtocol.isValidUrl(url)) ZolToolPrefs.setBridgeUrl(this, url)
        if (TransportProtocol.isValidPin(pin)) ZolToolPrefs.setPin(this, pin)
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

    private fun renderConnectionStatus(snapshot: TransportClient.StatusSnapshot) {
        val colorRes: Int
        val label: String
        when {
            snapshot.isPairedWithExtension -> {
                colorRes = R.color.status_connected
                val modeTag = getString(
                    if (snapshot.mode == ConnectionMode.BLUETOOTH) R.string.conn_mode_bluetooth else R.string.conn_mode_wifi,
                )
                label = "${getString(R.string.status_paired, snapshot.extensionCount)} · $modeTag"
            }
            snapshot.state == TransportClient.ConnectionState.CONNECTED -> {
                colorRes = R.color.status_waiting
                label = getString(R.string.status_waiting_extension)
            }
            snapshot.state == TransportClient.ConnectionState.CONNECTING -> {
                colorRes = R.color.status_connecting
                label = getString(R.string.status_connecting)
            }
            snapshot.state == TransportClient.ConnectionState.AUTHENTICATING -> {
                colorRes = R.color.status_connecting
                label = getString(R.string.status_authenticating)
            }
            snapshot.state == TransportClient.ConnectionState.AUTH_ERROR -> {
                colorRes = R.color.status_error
                label = getString(R.string.status_auth_error)
            }
            snapshot.state == TransportClient.ConnectionState.ERROR -> {
                colorRes = R.color.status_error
                label = getString(R.string.status_error)
            }
            else -> {
                colorRes = R.color.status_disconnected
                label = getString(R.string.status_disconnected)
            }
        }

        viewStatusDot.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
        tvConnectionStatus.text = label

        if (!snapshot.errorMessage.isNullOrBlank() &&
            (snapshot.state == TransportClient.ConnectionState.ERROR ||
                snapshot.state == TransportClient.ConnectionState.AUTH_ERROR)
        ) {
            tvConnectionError.text = when (snapshot.errorMessage) {
                "INVALID_URL" -> getString(R.string.err_invalid_url)
                "INVALID_PIN" -> getString(R.string.err_invalid_pin)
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
            tvActiveMacroLabel.text = getString(
                R.string.macro_running_banner,
                status.name,
                status.stepIndex,
                status.totalSteps,
            )
        } else {
            layoutActiveMacro.visibility = View.GONE
        }
    }

    private fun reloadMacros() {
        macros = MacroStorage.loadMacros(this)
        cardMacrosEmpty.visibility = if (macros.isEmpty()) View.VISIBLE else View.GONE
        rvMacros.visibility = if (macros.isEmpty()) View.GONE else View.VISIBLE
        macrosAdapter.notifyDataSetChanged()
    }

    private fun checkForUpdates(silent: Boolean) {
        if (!silent) {
            btnCheckUpdates.isEnabled = false
            tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.text_muted))
            tvUpdateStatus.setText(R.string.update_checking)
            tvUpdateStatus.visibility = View.VISIBLE
        }
        UpdateManager.checkForUpdates { result ->
            btnCheckUpdates.isEnabled = true
            result.onSuccess { info ->
                if (info.isUpdateAvailable) {
                    tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.color_accent))
                    tvUpdateStatus.text = getString(R.string.update_available_title, info.version)
                    tvUpdateStatus.visibility = View.VISIBLE
                    UpdateManager.showUpdateDialog(this, info) { statusMsg ->
                        tvUpdateStatus.text = statusMsg
                        tvUpdateStatus.visibility = View.VISIBLE
                    }
                } else if (!silent) {
                    tvUpdateStatus.setTextColor(ContextCompat.getColor(this, R.color.status_connected))
                    tvUpdateStatus.text = getString(R.string.update_up_to_date, BuildConfig.VERSION_NAME)
                    tvUpdateStatus.visibility = View.VISIBLE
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

    // TransportClient.Listener
    override fun onStatusChanged(snapshot: TransportClient.StatusSnapshot) {
        renderConnectionStatus(snapshot)
    }

    override fun onMacroStatus(status: MacroExecutionStatus) {
        renderMacroStatus(status)
    }

    override fun onPhoneCopied(phone: String) {
        Toast.makeText(this, getString(R.string.toast_phone_copied, phone), Toast.LENGTH_SHORT).show()
    }

    override fun onCommandResult(command: String, ok: Boolean, message: String?) {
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
                viewColor.setBackgroundColor(macro.parsedColor())
                tvName.text = macro.name
                tvSubtitle.text = if (macro.steps.size <= 1) {
                    val first = macro.steps.firstOrNull()
                    if (first != null) {
                        getString(first.type.labelRes)
                    } else {
                        getString(R.string.macro_subtitle_single)
                    }
                } else {
                    getString(
                        R.string.macro_subtitle_steps,
                        macro.steps.size,
                        formatDurationShort(macro.totalDelayMs()),
                    )
                }

                switchOverlay.setOnCheckedChangeListener(null)
                switchOverlay.isChecked = macro.showOnOverlay
                switchOverlay.setOnCheckedChangeListener { _, checked ->
                    val updated = MacroStorage.upsertMacro(this@MainActivity, macro.copy(showOnOverlay = checked))
                    ActiveTransport.sendSyncMacros(updated)
                }

                btnUp.isEnabled = position > 0
                btnUp.alpha = if (position > 0) 1f else 0.35f
                btnDown.isEnabled = position < macros.lastIndex
                btnDown.alpha = if (position < macros.lastIndex) 1f else 0.35f

                btnRun.setOnClickListener {
                    if (!ActiveTransport.lastStatus.isPairedWithExtension) {
                        Toast.makeText(this@MainActivity, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
                        return@setOnClickListener
                    }
                    ActiveTransport.sendRunMacro(macro)
                }

                btnUp.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos > 0) {
                        val updated = MacroStorage.moveMacro(this@MainActivity, pos, pos - 1)
                        ActiveTransport.sendSyncMacros(updated)
                    }
                }

                btnDown.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos in 0 until macros.lastIndex) {
                        val updated = MacroStorage.moveMacro(this@MainActivity, pos, pos + 1)
                        ActiveTransport.sendSyncMacros(updated)
                    }
                }

                btnDuplicate.setOnClickListener {
                    val updated = MacroStorage.duplicateMacro(this@MainActivity, macro.id)
                    ActiveTransport.sendSyncMacros(updated)
                    Toast.makeText(this@MainActivity, R.string.toast_macro_duplicated, Toast.LENGTH_SHORT).show()
                }

                btnEdit.setOnClickListener {
                    val intent = Intent(this@MainActivity, MacroEditorActivity::class.java)
                        .putExtra(MacroEditorActivity.EXTRA_MACRO_ID, macro.id)
                    macroEditorLauncher.launch(intent)
                }

                btnDelete.setOnClickListener {
                    MaterialAlertDialogBuilder(this@MainActivity)
                        .setTitle(R.string.delete_macro_title)
                        .setMessage(getString(R.string.delete_macro_msg, macro.name))
                        .setPositiveButton(R.string.btn_delete) { _, _ ->
                            val updated = MacroStorage.deleteMacro(this@MainActivity, macro.id)
                            ActiveTransport.sendSyncMacros(updated)
                        }
                        .setNegativeButton(R.string.btn_cancel, null)
                        .show()
                }
            }
        }
    }
}
