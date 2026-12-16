package com.zoltool.proautomation

import android.Manifest
import android.annotation.SuppressLint
import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.content.Context
import android.content.Intent
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.tabs.TabLayout
import com.google.android.material.textfield.TextInputEditText
import com.zoltool.app.R
import com.zoltool.app.ThemeAndLocaleHelper
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

/**
 * Isolated Activity hosting the "Smart Automation (Pro)" workspace:
 *  - Tab 0: Local gesture recording & playback (AccessibilityService + Overlay)
 *  - Tab 1: Voice commands & app-scoped voice scrolling (SpeechRecognizer, AR/EN)
 *  - Tab 2: Fixed-time scheduled tasks & messages (AlarmManager + WorkManager)
 */
class ProAutomationActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_INITIAL_TAB = "extra_initial_tab"
        const val EXTRA_EDIT_MACRO_ID = "extra_edit_macro_id"
    }

    private data class InstalledApp(val label: String, val packageName: String)

    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private lateinit var layoutLocked: View
    private lateinit var layoutContent: View
    private lateinit var tvBadge: TextView
    private lateinit var tabLayout: TabLayout
    private lateinit var panelGestures: View
    private lateinit var panelVoice: View
    private lateinit var panelSchedule: View

    // Tab 0: Gestures
    private lateinit var viewA11yDot: View
    private lateinit var tvA11yStatus: TextView
    private lateinit var btnEnableA11y: MaterialButton
    private lateinit var bannerPlaying: View
    private lateinit var tvPlayingLabel: TextView
    private lateinit var btnStopPlayback: MaterialButton
    private lateinit var tvGesturesEmpty: TextView
    private lateinit var containerGestures: LinearLayout

    // Tab 1: Voice
    private lateinit var bannerVoiceA11y: View
    private lateinit var viewVoiceA11yDot: View
    private lateinit var tvVoiceA11yWarning: TextView
    private lateinit var viewVoiceDot: View
    private lateinit var tvVoiceStatus: TextView
    private lateinit var tvVoiceHeard: TextView
    private lateinit var btnToggleVoice: MaterialButton
    private lateinit var switchVoiceScroll: SwitchMaterial
    private lateinit var switchVoiceAllApps: SwitchMaterial
    private lateinit var switchVoiceFloatingPill: SwitchMaterial
    private lateinit var btnPickScrollApps: MaterialButton
    private lateinit var tvVoiceScrollApps: TextView
    private lateinit var spinnerVoiceLang: Spinner
    private lateinit var etVoiceDown: TextInputEditText
    private lateinit var etVoiceUp: TextInputEditText
    private lateinit var tvVoiceCmdsEmpty: TextView
    private lateinit var containerVoiceCmds: LinearLayout
    private var selectedScrollPackages: MutableList<String> = mutableListOf()
    private var isHydratingVoice: Boolean = false
    private var cachedLaunchableApps: List<InstalledApp>? = null

    // Tab 2: Schedule
    private lateinit var bannerBatteryOpt: View
    private lateinit var bannerExactAlarm: View
    private lateinit var tvSchedulesEmpty: TextView
    private lateinit var containerSchedules: LinearLayout

    private val audioPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            toggleVoiceListening()
        } else {
            Toast.makeText(this, R.string.pro_voice_perm_required, Toast.LENGTH_LONG).show()
            renderVoiceStatus(VoiceCommandService.currentStatus)
        }
    }

    private val notifPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) {
        // Proceed regardless; notification is helpful but not mandatory for listening.
        startVoiceServiceNow()
    }

    private val overlayPermLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) {
        if (Settings.canDrawOverlays(this)) {
            startGestureRecordingWithChecks()
        }
    }

    private val storageListener: () -> Unit = {
        runOnUiThread {
            renderGesturesList()
            renderVoiceCommandsList()
            renderSchedulesList()
        }
    }

    private val a11yListener: (Boolean) -> Unit = {
        runOnUiThread { renderAccessibilityStatus() }
    }

    private val playbackListener = object : ProAccessibilityService.PlaybackListener {
        override fun onPlaybackStateChanged(isPlaying: Boolean, macroName: String, progressText: String) {
            runOnUiThread { renderPlaybackBanner(isPlaying, macroName, progressText) }
        }
    }

    private val voiceListener: (VoiceCommandService.VoiceStatus) -> Unit = { status ->
        runOnUiThread { renderVoiceStatus(status) }
    }

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(ThemeAndLocaleHelper.wrapActivityContext(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeAndLocaleHelper.applyNightMode(ThemeAndLocaleHelper.getSavedTheme(this))
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_pro_automation)
        ThemeAndLocaleHelper.syncSystemBars(this)
        window.decorView.layoutDirection = if (ThemeAndLocaleHelper.isRtl(this)) {
            View.LAYOUT_DIRECTION_RTL
        } else {
            View.LAYOUT_DIRECTION_LTR
        }

        bindViews()
        setupHeaderAndTabs()
        setupListeners()
        hydrateVoiceScrollConfig()
        applyAccessGate()

        val initialTab = intent.getIntExtra(EXTRA_INITIAL_TAB, 0).coerceIn(0, 2)
        tabLayout.getTabAt(initialTab)?.select()
        showTab(initialTab)

        handleEditMacroIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        val tab = intent.getIntExtra(EXTRA_INITIAL_TAB, -1)
        if (tab in 0..2) {
            tabLayout.getTabAt(tab)?.select()
            showTab(tab)
        }
        handleEditMacroIntent(intent)
    }

    private fun handleEditMacroIntent(intent: Intent?) {
        val macroId = intent?.getStringExtra(EXTRA_EDIT_MACRO_ID) ?: return
        intent.removeExtra(EXTRA_EDIT_MACRO_ID)
        val macro = ProAutomationStorage.getGestureMacroById(this, macroId) ?: return
        showGestureMacroDialog(macro)
    }

    override fun onStart() {
        super.onStart()
        cachedLaunchableApps = null
        ProAutomationStorage.addListener(storageListener)
        ProAccessibilityService.addConnectionListener(a11yListener)
        ProAccessibilityService.addPlaybackListener(playbackListener)
        VoiceCommandService.addListener(voiceListener)
        refreshAll()
    }

    override fun onPause() {
        if (this::etVoiceDown.isInitialized) {
            saveVoiceScrollConfig(silent = true, reloadIfRunning = false)
        }
        super.onPause()
    }

    override fun onStop() {
        ProAutomationStorage.removeListener(storageListener)
        ProAccessibilityService.removeConnectionListener(a11yListener)
        ProAccessibilityService.removePlaybackListener(playbackListener)
        VoiceCommandService.removeListener(voiceListener)
        super.onStop()
    }

    override fun onDestroy() {
        uiScope.cancel()
        super.onDestroy()
    }

    private fun bindViews() {
        layoutLocked = findViewById(R.id.layoutProLocked)
        layoutContent = findViewById(R.id.layoutProContent)
        tvBadge = findViewById(R.id.tvProBadge)
        tabLayout = findViewById(R.id.tabLayoutPro)
        panelGestures = findViewById(R.id.panelGestures)
        panelVoice = findViewById(R.id.panelVoice)
        panelSchedule = findViewById(R.id.panelSchedule)

        viewA11yDot = findViewById(R.id.viewA11yDot)
        tvA11yStatus = findViewById(R.id.tvA11yStatus)
        btnEnableA11y = findViewById(R.id.btnEnableA11y)
        bannerPlaying = findViewById(R.id.bannerProPlaying)
        tvPlayingLabel = findViewById(R.id.tvProPlayingLabel)
        btnStopPlayback = findViewById(R.id.btnProStopPlayback)
        tvGesturesEmpty = findViewById(R.id.tvGesturesEmpty)
        containerGestures = findViewById(R.id.containerGestures)

        bannerVoiceA11y = findViewById(R.id.bannerVoiceA11y)
        viewVoiceA11yDot = findViewById(R.id.viewVoiceA11yDot)
        tvVoiceA11yWarning = findViewById(R.id.tvVoiceA11yWarning)
        viewVoiceDot = findViewById(R.id.viewVoiceDot)
        tvVoiceStatus = findViewById(R.id.tvVoiceStatus)
        tvVoiceHeard = findViewById(R.id.tvVoiceHeard)
        btnToggleVoice = findViewById(R.id.btnToggleVoice)
        switchVoiceScroll = findViewById(R.id.switchVoiceScroll)
        switchVoiceAllApps = findViewById(R.id.switchVoiceAllApps)
        switchVoiceFloatingPill = findViewById(R.id.switchVoiceFloatingPill)
        btnPickScrollApps = findViewById(R.id.btnPickScrollApps)
        tvVoiceScrollApps = findViewById(R.id.tvVoiceScrollApps)
        spinnerVoiceLang = findViewById(R.id.spinnerVoiceLang)
        etVoiceDown = findViewById(R.id.etVoiceDownKeywords)
        etVoiceUp = findViewById(R.id.etVoiceUpKeywords)
        tvVoiceCmdsEmpty = findViewById(R.id.tvVoiceCmdsEmpty)
        containerVoiceCmds = findViewById(R.id.containerVoiceCmds)

        bannerBatteryOpt = findViewById(R.id.bannerBatteryOpt)
        bannerExactAlarm = findViewById(R.id.bannerExactAlarm)
        tvSchedulesEmpty = findViewById(R.id.tvSchedulesEmpty)
        containerSchedules = findViewById(R.id.containerSchedules)
    }

    private fun applyAccessGate() {
        val state = ProAccessManager.getAccessState(this)
        when (state) {
            ProAccessManager.AccessState.LOCKED -> {
                layoutLocked.visibility = View.VISIBLE
                layoutContent.visibility = View.GONE
                tvBadge.setText(R.string.pro_badge_locked)
            }

            ProAccessManager.AccessState.LICENSED -> {
                layoutLocked.visibility = View.GONE
                layoutContent.visibility = View.VISIBLE
                tvBadge.setText(R.string.pro_badge_active)
            }

            ProAccessManager.AccessState.TRIAL_OPEN -> {
                layoutLocked.visibility = View.GONE
                layoutContent.visibility = View.VISIBLE
                tvBadge.setText(R.string.pro_badge_beta)
            }
        }
    }

    private fun setupHeaderAndTabs() {
        findViewById<View>(R.id.btnProBack).setOnClickListener { finish() }

        tabLayout.addTab(tabLayout.newTab().setText(R.string.pro_tab_gestures))
        tabLayout.addTab(tabLayout.newTab().setText(R.string.pro_tab_voice))
        tabLayout.addTab(tabLayout.newTab().setText(R.string.pro_tab_schedule))
        tabLayout.addOnTabSelectedListener(object : TabLayout.OnTabSelectedListener {
            override fun onTabSelected(tab: TabLayout.Tab) = showTab(tab.position)
            override fun onTabUnselected(tab: TabLayout.Tab) {}
            override fun onTabReselected(tab: TabLayout.Tab) {}
        })

        val langItems = listOf(
            getString(R.string.pro_voice_lang_auto),
            getString(R.string.pro_voice_lang_ar),
            getString(R.string.pro_voice_lang_en),
        )
        spinnerVoiceLang.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, langItems)
    }

    private fun showTab(index: Int) {
        panelGestures.visibility = if (index == 0) View.VISIBLE else View.GONE
        panelVoice.visibility = if (index == 1) View.VISIBLE else View.GONE
        panelSchedule.visibility = if (index == 2) View.VISIBLE else View.GONE
    }

    private fun setupListeners() {
        btnEnableA11y.setOnClickListener { showAccessibilityDisclosureDialog() }
        btnStopPlayback.setOnClickListener { ProAccessibilityService.stopPlayback() }
        findViewById<View>(R.id.btnRecordGesture).setOnClickListener { startGestureRecordingWithChecks() }
        findViewById<View>(R.id.btnAddGestureManual).setOnClickListener { showGestureMacroDialog(null) }

        btnToggleVoice.setOnClickListener { toggleVoiceListening() }
        findViewById<View>(R.id.btnVoiceEnableA11y).setOnClickListener { showAccessibilityDisclosureDialog() }
        btnPickScrollApps.setOnClickListener { openMultiAppPicker() }
        findViewById<View>(R.id.btnSaveVoiceScroll).setOnClickListener {
            saveVoiceScrollConfig(silent = false, reloadIfRunning = true)
        }
        findViewById<View>(R.id.btnAddVoiceCmd).setOnClickListener { showVoiceCommandDialog(null) }

        switchVoiceScroll.setOnCheckedChangeListener { _, _ ->
            if (!isHydratingVoice) saveVoiceScrollConfig(silent = true, reloadIfRunning = true)
        }
        switchVoiceAllApps.setOnCheckedChangeListener { _, _ ->
            if (!isHydratingVoice) {
                renderSelectedScrollAppsLabel()
                saveVoiceScrollConfig(silent = true, reloadIfRunning = true)
            }
        }
        switchVoiceFloatingPill.setOnCheckedChangeListener { _, checked ->
            if (!isHydratingVoice) {
                if (checked && !Settings.canDrawOverlays(this)) {
                    MaterialAlertDialogBuilder(this)
                        .setTitle(R.string.pro_overlay_perm_title)
                        .setMessage(R.string.pro_overlay_perm_body)
                        .setNegativeButton(R.string.btn_cancel, null)
                        .setPositiveButton(R.string.btn_grant) { _, _ ->
                            runCatching {
                                startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                            }
                        }
                        .show()
                }
                saveVoiceScrollConfig(silent = true, reloadIfRunning = true)
            }
        }
        spinnerVoiceLang.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (!isHydratingVoice) saveVoiceScrollConfig(silent = true, reloadIfRunning = true)
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }

        findViewById<View>(R.id.btnDisableBatteryOpt).setOnClickListener { requestIgnoreBatteryOptimizations() }
        findViewById<View>(R.id.btnAllowExactAlarm).setOnClickListener { requestExactAlarmPermission() }
        findViewById<View>(R.id.btnAddSchedule).setOnClickListener { showScheduleTaskDialog(null) }
    }

    private fun refreshAll() {
        applyAccessGate()
        renderAccessibilityStatus()
        renderPlaybackBanner(ProAccessibilityService.isPlaying, "", "")
        renderGesturesList()
        renderVoiceStatus(VoiceCommandService.currentStatus)
        renderVoiceCommandsList()
        renderScheduleWarnings()
        renderSchedulesList()
    }

    // --- Tab 0: Gestures ---

    private fun renderAccessibilityStatus() {
        val connected = ProAccessibilityService.isConnected()
        val enabledInSettings = ProAccessibilityService.isServiceEnabledInSettings(this)
        val (colorRes, statusRes) = when {
            connected -> R.color.status_connected to R.string.pro_a11y_enabled
            enabledInSettings -> R.color.status_connecting to R.string.pro_a11y_needs_restart
            else -> R.color.status_error to R.string.pro_a11y_disabled
        }
        val tint = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
        viewA11yDot.backgroundTintList = tint
        tvA11yStatus.setText(statusRes)
        btnEnableA11y.setText(if (connected) R.string.btn_grant else R.string.pro_btn_enable)

        bannerVoiceA11y.visibility = if (connected) View.GONE else View.VISIBLE
        if (!connected) {
            viewVoiceA11yDot.backgroundTintList = tint
            tvVoiceA11yWarning.setText(
                if (enabledInSettings) R.string.pro_voice_a11y_restart_banner else R.string.pro_voice_a11y_banner,
            )
        }
    }

    private fun renderPlaybackBanner(isPlaying: Boolean, name: String, progress: String) {
        bannerPlaying.visibility = if (isPlaying) View.VISIBLE else View.GONE
        if (isPlaying) {
            tvPlayingLabel.text = getString(R.string.pro_playing_pill, name, progress)
        }
    }

    private fun showAccessibilityDisclosureDialog() {
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.pro_a11y_disclosure_title)
            .setMessage(R.string.pro_a11y_disclosure_body)
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.pro_a11y_disclosure_agree) { _, _ ->
                ProAutomationStorage.setAcceptedAccessibilityDisclosure(this, true)
                try {
                    startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                } catch (_: Exception) {
                    startActivity(Intent(Settings.ACTION_SETTINGS))
                }
            }
            .show()
    }

    private fun startGestureRecordingWithChecks() {
        if (!Settings.canDrawOverlays(this)) {
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.pro_overlay_perm_title)
                .setMessage(R.string.pro_overlay_perm_body)
                .setNegativeButton(R.string.btn_cancel, null)
                .setPositiveButton(R.string.btn_grant) { _, _ ->
                    val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
                    overlayPermLauncher.launch(intent)
                }
                .show()
            return
        }
        if (!ProAccessibilityService.isConnected()) {
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.pro_a11y_disclosure_title)
                .setMessage(R.string.pro_a11y_record_recommend)
                .setNegativeButton(R.string.pro_btn_enable) { _, _ -> showAccessibilityDisclosureDialog() }
                .setPositiveButton(R.string.pro_btn_record_anyway) { _, _ ->
                    GestureRecorderOverlayService.startRecording(this)
                    moveTaskToBack(true)
                }
                .show()
            return
        }
        GestureRecorderOverlayService.startRecording(this)
        moveTaskToBack(true)
    }

    private fun renderGesturesList() {
        val macros = ProAutomationStorage.loadGestureMacros(this)
        tvGesturesEmpty.visibility = if (macros.isEmpty()) View.VISIBLE else View.GONE
        containerGestures.removeAllViews()
        for (macro in macros) {
            val view = layoutInflater.inflate(R.layout.item_pro_card, containerGestures, false)
            view.findViewById<View>(R.id.viewProItemBar).backgroundTintList =
                ColorStateList.valueOf(ContextCompat.getColor(this, R.color.color_primary))
            view.findViewById<TextView>(R.id.tvProItemTitle).text = macro.name
            val taps = macro.steps.count { it.actionType == GestureActionType.GESTURE && !it.isSwipe }
            val swipes = macro.steps.count { it.actionType == GestureActionType.GESTURE && it.isSwipe }
            val actions = macro.steps.size - taps - swipes
            view.findViewById<TextView>(R.id.tvProItemSubtitle).text = if (actions > 0) {
                getString(R.string.pro_gesture_summary_actions, macro.steps.size, taps, swipes, actions, macro.repeatCount)
            } else {
                getString(R.string.pro_gesture_summary, macro.steps.size, taps, swipes, macro.repeatCount)
            }

            val btnPlay = view.findViewById<MaterialButton>(R.id.btnProItemPrimary)
            btnPlay.setText(R.string.pro_btn_play)
            btnPlay.setOnClickListener {
                if (!ProAccessibilityService.isConnected()) {
                    showAccessibilityDisclosureDialog()
                    return@setOnClickListener
                }
                ProAccessibilityService.playMacro(this, macro) { ok, err ->
                    runOnUiThread {
                        if (!ok && err != null && err != "Stopped") {
                            Toast.makeText(this, err, Toast.LENGTH_SHORT).show()
                        }
                    }
                }
                moveTaskToBack(true)
            }
            view.findViewById<ImageButton>(R.id.btnProItemEdit).setOnClickListener {
                showGestureMacroDialog(macro)
            }
            view.findViewById<ImageButton>(R.id.btnProItemDelete).setOnClickListener {
                confirmDelete(macro.name) { ProAutomationStorage.deleteGestureMacro(this, macro.id) }
            }
            containerGestures.addView(view)
        }
    }

    private fun showGestureMacroDialog(existing: LocalGestureMacro?) {
        val dm = resources.displayMetrics
        val pad = (16 * dm.density).toInt()
        val steps = (existing?.steps ?: emptyList()).toMutableList()

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        val etName = EditText(this).apply {
            hint = getString(R.string.pro_field_name)
            setText(existing?.name ?: "")
        }
        val etRepeat = EditText(this).apply {
            hint = getString(R.string.pro_field_repeat)
            inputType = InputType.TYPE_CLASS_NUMBER
            setText((existing?.repeatCount ?: 1).toString())
        }
        val tvStepsHeader = TextView(this).apply {
            text = getString(R.string.pro_steps_label, steps.size)
            setPadding(0, (12 * dm.density).toInt(), 0, (6 * dm.density).toInt())
        }
        val stepsListLayout = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        fun rebuildStepsUi() {
            tvStepsHeader.text = getString(R.string.pro_steps_label, steps.size)
            stepsListLayout.removeAllViews()
            steps.forEachIndexed { idx, st ->
                val row = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    setPadding(0, (4 * dm.density).toInt(), 0, (4 * dm.density).toInt())
                }
                val desc = when (st.actionType) {
                    GestureActionType.TYPE_TEXT -> {
                        val preview = st.text.replace('\n', ' ').let { if (it.length > 28) it.take(28) + "…" else it }
                        "#${idx + 1} ${getString(R.string.pro_step_type_text)}: \"$preview\" • +${st.delayBeforeMs}ms"
                    }
                    GestureActionType.PASTE_CLIPBOARD ->
                        "#${idx + 1} ${getString(R.string.pro_step_paste_clipboard)} • +${st.delayBeforeMs}ms"
                    GestureActionType.COPY_SELECTION ->
                        "#${idx + 1} ${getString(R.string.pro_step_copy_selection)} • +${st.delayBeforeMs}ms"
                    GestureActionType.GESTURE -> if (st.isSwipe) {
                        "#${idx + 1} Swipe (${st.startX.roundToInt()},${st.startY.roundToInt()})→(${st.endX.roundToInt()},${st.endY.roundToInt()}) • ${st.durationMs}ms • +${st.delayBeforeMs}ms"
                    } else {
                        "#${idx + 1} Tap (${st.startX.roundToInt()},${st.startY.roundToInt()}) • ${st.durationMs}ms • +${st.delayBeforeMs}ms"
                    }
                }
                row.addView(TextView(this).apply {
                    text = desc
                    textSize = 11.5f
                }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
                val btnRm = TextView(this).apply {
                    text = "✕"
                    setPadding((8 * dm.density).toInt(), 0, (4 * dm.density).toInt(), 0)
                    setTextColor(ContextCompat.getColor(this@ProAutomationActivity, R.color.status_error))
                    setOnClickListener {
                        steps.removeAt(idx)
                        rebuildStepsUi()
                    }
                }
                row.addView(btnRm)
                stepsListLayout.addView(row)
            }
        }
        rebuildStepsUi()

        val btnAddStep = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            setText(R.string.btn_add_step)
            setOnClickListener {
                showAddGestureStepDialog { newStep ->
                    steps.add(newStep)
                    rebuildStepsUi()
                }
            }
        }

        root.addView(etName)
        root.addView(etRepeat)
        root.addView(tvStepsHeader)
        root.addView(stepsListLayout)
        root.addView(btnAddStep)

        val scroll = ScrollView(this).apply { addView(root) }
        MaterialAlertDialogBuilder(this)
            .setTitle(if (existing == null) R.string.pro_dlg_new_gesture else R.string.pro_dlg_edit_gesture)
            .setView(scroll)
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_save) { _, _ ->
                val name = etName.text.toString().trim().ifBlank { getString(R.string.pro_tab_gestures) }
                val repeat = etRepeat.text.toString().trim().toIntOrNull()?.coerceIn(1, 999) ?: 1
                if (steps.isEmpty()) {
                    Toast.makeText(this, R.string.pro_err_no_steps, Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                val saved = (existing ?: LocalGestureMacro(name = name)).copy(
                    name = name,
                    repeatCount = repeat,
                    steps = steps.toList(),
                )
                ProAutomationStorage.upsertGestureMacro(this, saved)
            }
            .show()
    }

    private fun showAddGestureStepDialog(onAdd: (GestureStep) -> Unit) {
        val dm = resources.displayMetrics
        val pad = (16 * dm.density).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        val stepTypes = listOf(
            GestureActionType.GESTURE to getString(R.string.pro_step_gesture),
            GestureActionType.TYPE_TEXT to getString(R.string.pro_step_type_text),
            GestureActionType.PASTE_CLIPBOARD to getString(R.string.pro_step_paste_clipboard),
            GestureActionType.COPY_SELECTION to getString(R.string.pro_step_copy_selection),
        )
        val spinner = Spinner(this).apply {
            adapter = ArrayAdapter(
                this@ProAutomationActivity,
                android.R.layout.simple_spinner_dropdown_item,
                stepTypes.map { it.second },
            )
        }
        val etSx = EditText(this).apply { hint = "Start X (px)"; inputType = InputType.TYPE_CLASS_NUMBER; setText((dm.widthPixels / 2).toString()) }
        val etSy = EditText(this).apply { hint = "Start Y (px)"; inputType = InputType.TYPE_CLASS_NUMBER; setText((dm.heightPixels * 0.7f).toInt().toString()) }
        val etEx = EditText(this).apply { hint = "End X (same for tap)"; inputType = InputType.TYPE_CLASS_NUMBER; setText((dm.widthPixels / 2).toString()) }
        val etEy = EditText(this).apply { hint = "End Y (same for tap)"; inputType = InputType.TYPE_CLASS_NUMBER; setText((dm.heightPixels * 0.3f).toInt().toString()) }
        val etDur = EditText(this).apply { hint = "Duration (ms)"; inputType = InputType.TYPE_CLASS_NUMBER; setText("250") }
        val etText = EditText(this).apply {
            hint = getString(R.string.pro_hint_exact_text)
            inputType = InputType.TYPE_CLASS_TEXT or
                InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            maxLines = 4
            visibility = View.GONE
        }
        val tvActionHint = TextView(this).apply {
            textSize = 11.5f
            setTextColor(ContextCompat.getColor(this@ProAutomationActivity, R.color.text_secondary))
            setPadding(0, (4 * dm.density).toInt(), 0, (4 * dm.density).toInt())
            visibility = View.GONE
        }
        val etDelay = EditText(this).apply { hint = "Delay before (ms)"; inputType = InputType.TYPE_CLASS_NUMBER; setText("300") }
        listOf(spinner, etSx, etSy, etEx, etEy, etDur, etText, tvActionHint, etDelay).forEach { box.addView(it) }

        fun applyTypeVisibility(selected: GestureActionType) {
            val isGesture = selected == GestureActionType.GESTURE
            val gestureVis = if (isGesture) View.VISIBLE else View.GONE
            listOf(etSx, etSy, etEx, etEy, etDur).forEach { it.visibility = gestureVis }
            etText.visibility = if (selected == GestureActionType.TYPE_TEXT) View.VISIBLE else View.GONE
            tvActionHint.visibility = when (selected) {
                GestureActionType.PASTE_CLIPBOARD -> {
                    tvActionHint.setText(R.string.pro_hint_paste_clipboard)
                    View.VISIBLE
                }
                GestureActionType.COPY_SELECTION -> {
                    tvActionHint.setText(R.string.pro_hint_copy_selection)
                    View.VISIBLE
                }
                else -> View.GONE
            }
        }
        spinner.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                applyTypeVisibility(stepTypes.getOrNull(position)?.first ?: GestureActionType.GESTURE)
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }

        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.btn_add_step)
            .setView(ScrollView(this).apply { addView(box) })
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_save) { _, _ ->
                val chosen = stepTypes.getOrNull(spinner.selectedItemPosition)?.first ?: GestureActionType.GESTURE
                val delayMs = etDelay.text.toString().toLongOrNull()?.coerceAtLeast(0L) ?: 0L
                val step = when (chosen) {
                    GestureActionType.GESTURE -> GestureStep(
                        startX = etSx.text.toString().toFloatOrNull() ?: 100f,
                        startY = etSy.text.toString().toFloatOrNull() ?: 100f,
                        endX = etEx.text.toString().toFloatOrNull() ?: 100f,
                        endY = etEy.text.toString().toFloatOrNull() ?: 100f,
                        durationMs = etDur.text.toString().toLongOrNull()?.coerceIn(20L, 10_000L) ?: 80L,
                        delayBeforeMs = delayMs,
                    )
                    GestureActionType.TYPE_TEXT -> GestureStep(
                        durationMs = 50L,
                        delayBeforeMs = delayMs,
                        actionType = GestureActionType.TYPE_TEXT,
                        text = etText.text?.toString().orEmpty(),
                    )
                    else -> GestureStep(
                        durationMs = 50L,
                        delayBeforeMs = delayMs,
                        actionType = chosen,
                    )
                }
                if (chosen == GestureActionType.TYPE_TEXT && step.text.isEmpty()) {
                    Toast.makeText(this, R.string.pro_err_empty_text, Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                onAdd(step)
            }
            .show()
    }

    // --- Tab 1: Voice ---

    private fun hydrateVoiceScrollConfig() {
        val cfg = ProAutomationStorage.loadVoiceScrollConfig(this)
        isHydratingVoice = true
        try {
            switchVoiceScroll.isChecked = cfg.enabled
            switchVoiceAllApps.isChecked = cfg.allApps
            switchVoiceFloatingPill.isChecked = cfg.showFloatingIndicator
            selectedScrollPackages = cfg.targetPackages.toMutableList()
            renderSelectedScrollAppsLabel()
            spinnerVoiceLang.setSelection(
                when (cfg.language) {
                    "ar" -> 1
                    "en" -> 2
                    else -> 0
                },
                false,
            )
            etVoiceDown.setText(cfg.downKeywords.joinToString(", "))
            etVoiceUp.setText(cfg.upKeywords.joinToString(", "))
        } finally {
            isHydratingVoice = false
        }
    }

    private fun renderSelectedScrollAppsLabel() {
        btnPickScrollApps.isEnabled = !switchVoiceAllApps.isChecked
        tvVoiceScrollApps.text = when {
            switchVoiceAllApps.isChecked -> getString(R.string.pro_voice_all_apps_active)
            selectedScrollPackages.isEmpty() -> getString(R.string.pro_voice_no_apps)
            else -> {
                val labels = selectedScrollPackages.map { pkg -> resolveAppLabel(pkg) }
                getString(R.string.pro_voice_apps_selected, labels.size, labels.take(4).joinToString(", "))
            }
        }
    }

    private fun saveVoiceScrollConfig(silent: Boolean = false, reloadIfRunning: Boolean = true) {
        val down = etVoiceDown.text?.toString().orEmpty()
            .split(',', '،', '\n').map { it.trim() }.filter { it.isNotEmpty() }
            .ifEmpty { VoiceScrollConfig.DEFAULT_DOWN_KEYWORDS }
        val up = etVoiceUp.text?.toString().orEmpty()
            .split(',', '،', '\n').map { it.trim() }.filter { it.isNotEmpty() }
            .ifEmpty { VoiceScrollConfig.DEFAULT_UP_KEYWORDS }
        val lang = when (spinnerVoiceLang.selectedItemPosition) {
            1 -> "ar"
            2 -> "en"
            else -> "auto"
        }
        val prev = ProAutomationStorage.loadVoiceScrollConfig(this)
        val cfg = VoiceScrollConfig(
            enabled = switchVoiceScroll.isChecked,
            targetPackages = selectedScrollPackages.distinct(),
            downKeywords = down,
            upKeywords = up,
            language = lang,
            swipeDurationMs = prev.swipeDurationMs,
            allApps = switchVoiceAllApps.isChecked,
            showFloatingIndicator = switchVoiceFloatingPill.isChecked,
        )
        if (cfg != prev) {
            ProAutomationStorage.saveVoiceScrollConfig(this, cfg)
            if (reloadIfRunning) {
                VoiceCommandService.reloadConfig(this)
            }
        }
        if (!silent) {
            Toast.makeText(this, R.string.pro_toast_saved, Toast.LENGTH_SHORT).show()
        }
    }

    private fun toggleVoiceListening() {
        if (VoiceCommandService.currentStatus.isListening) {
            VoiceCommandService.stop(this)
            return
        }

        val commands = ProAutomationStorage.loadVoiceCommands(this)
        // Auto-enable voice scrolling if the user picked apps (or enabled All Apps) and forgot the toggle.
        if (!switchVoiceScroll.isChecked && (selectedScrollPackages.isNotEmpty() || switchVoiceAllApps.isChecked) && commands.isEmpty()) {
            isHydratingVoice = true
            switchVoiceScroll.isChecked = true
            isHydratingVoice = false
        }
        // Always persist latest UI choices before starting the background service.
        saveVoiceScrollConfig(silent = true, reloadIfRunning = false)

        val needsAccessibility = switchVoiceScroll.isChecked ||
            commands.any { it.enabled && it.actionType != VoiceActionType.OPEN_APP }
        if (needsAccessibility && !ProAccessibilityService.isConnected()) {
            val enabledInSettings = ProAccessibilityService.isServiceEnabledInSettings(this)
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.pro_a11y_disclosure_title)
                .setMessage(
                    if (enabledInSettings) R.string.pro_voice_a11y_restart_banner else R.string.pro_voice_a11y_required_dialog,
                )
                .setNegativeButton(R.string.btn_cancel, null)
                .setPositiveButton(R.string.pro_btn_enable) { _, _ ->
                    if (enabledInSettings) {
                        runCatching { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
                    } else {
                        showAccessibilityDisclosureDialog()
                    }
                }
                .show()
            return
        }

        if (!VoiceCommandService.hasAudioPermission(this)) {
            audioPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
            return
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) {
            notifPermLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            return
        }

        startVoiceServiceNow()
    }

    private fun startVoiceServiceNow() {
        val commands = ProAutomationStorage.loadVoiceCommands(this)
        val started = VoiceCommandService.start(this)
        if (started) {
            if (!switchVoiceAllApps.isChecked && selectedScrollPackages.isEmpty() && commands.isEmpty()) {
                Toast.makeText(this, R.string.pro_voice_hint_pick_apps_first, Toast.LENGTH_LONG).show()
            } else {
                Toast.makeText(this, R.string.pro_voice_started_toast, Toast.LENGTH_SHORT).show()
            }
        } else {
            val err = VoiceCommandService.currentStatus.error.ifBlank { getString(R.string.pro_voice_unavailable) }
            Toast.makeText(this, err, Toast.LENGTH_LONG).show()
        }
        renderVoiceStatus(VoiceCommandService.currentStatus)
    }

    private fun renderVoiceStatus(status: VoiceCommandService.VoiceStatus) {
        val colorRes = when {
            status.isListening && status.error.isNotBlank() -> R.color.status_connecting
            status.isListening && status.ready -> R.color.status_connected
            status.isListening -> R.color.status_connecting
            else -> R.color.status_disconnected
        }
        viewVoiceDot.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, colorRes))
        tvVoiceStatus.text = when {
            status.isListening && status.locale.isNotBlank() ->
                "${getString(R.string.pro_voice_listening)} (${status.locale})"
            status.isListening -> getString(R.string.pro_voice_listening)
            else -> getString(R.string.pro_voice_idle)
        }
        btnToggleVoice.setText(if (status.isListening) R.string.pro_voice_stop else R.string.pro_voice_start)
        val btnColor = if (status.isListening) R.color.status_error else R.color.color_primary
        btnToggleVoice.backgroundTintList = ColorStateList.valueOf(ContextCompat.getColor(this, btnColor))

        val details = buildString {
            if (status.lastHeard.isNotBlank()) append(getString(R.string.pro_voice_last_heard, status.lastHeard))
            if (status.lastAction.isNotBlank()) {
                if (isNotEmpty()) append("\n")
                append(getString(R.string.pro_voice_last_action, status.lastAction))
            }
            if (status.info.isNotBlank()) {
                if (isNotEmpty()) append("\n")
                append(status.info)
            }
            if (status.error.isNotBlank()) {
                if (isNotEmpty()) append("\n")
                append(status.error)
            }
        }
        tvVoiceHeard.visibility = if (details.isBlank()) View.GONE else View.VISIBLE
        tvVoiceHeard.setTextColor(
            ContextCompat.getColor(
                this,
                if (status.error.isNotBlank()) R.color.status_error else R.color.text_muted,
            ),
        )
        tvVoiceHeard.text = details
    }

    private fun renderVoiceCommandsList() {
        val cmds = ProAutomationStorage.loadVoiceCommands(this)
        tvVoiceCmdsEmpty.visibility = if (cmds.isEmpty()) View.VISIBLE else View.GONE
        containerVoiceCmds.removeAllViews()
        for (cmd in cmds) {
            val view = layoutInflater.inflate(R.layout.item_pro_card, containerVoiceCmds, false)
            view.findViewById<View>(R.id.viewProItemBar).backgroundTintList =
                ColorStateList.valueOf(ContextCompat.getColor(this, R.color.color_accent))
            view.findViewById<TextView>(R.id.tvProItemTitle).text = cmd.name
            val actionDesc = when (cmd.actionType) {
                VoiceActionType.OPEN_APP -> getString(R.string.pro_act_open_app) + ": " +
                    cmd.targetAppLabel.ifBlank { resolveAppLabel(cmd.targetPackage) }
                VoiceActionType.WHATSAPP_SEND -> getString(R.string.pro_act_whatsapp) + ": " +
                    cmd.contactName.ifBlank { cmd.contactPhone }
                VoiceActionType.RUN_LOCAL_MACRO -> getString(R.string.pro_act_run_macro)
                VoiceActionType.SCROLL_DOWN -> getString(R.string.pro_voice_act_scroll_down)
                VoiceActionType.SCROLL_UP -> getString(R.string.pro_voice_act_scroll_up)
            }
            view.findViewById<TextView>(R.id.tvProItemSubtitle).text =
                "\"${cmd.triggerPhrases.joinToString(" / ")}\"\n$actionDesc"

            val sw = view.findViewById<SwitchMaterial>(R.id.switchProItem)
            sw.visibility = View.VISIBLE
            sw.isChecked = cmd.enabled
            sw.setOnCheckedChangeListener { _, checked ->
                ProAutomationStorage.upsertVoiceCommand(this, cmd.copy(enabled = checked))
            }

            val btnTest = view.findViewById<MaterialButton>(R.id.btnProItemPrimary)
            btnTest.setText(R.string.pro_btn_test_now)
            btnTest.setOnClickListener { testVoiceCommand(cmd) }

            view.findViewById<ImageButton>(R.id.btnProItemEdit).setOnClickListener { showVoiceCommandDialog(cmd) }
            view.findViewById<ImageButton>(R.id.btnProItemDelete).setOnClickListener {
                confirmDelete(cmd.name) { ProAutomationStorage.deleteVoiceCommand(this, cmd.id) }
            }
            containerVoiceCmds.addView(view)
        }
    }

    private fun testVoiceCommand(cmd: VoiceCommand) {
        val svc = ProAccessibilityService.instance
        when (cmd.actionType) {
            VoiceActionType.OPEN_APP -> {
                if (!ProAccessibilityService.openApp(this, cmd.targetPackage)) {
                    Toast.makeText(this, R.string.pro_err_open_app, Toast.LENGTH_SHORT).show()
                }
            }

            VoiceActionType.SCROLL_DOWN -> {
                if (svc == null) showAccessibilityDisclosureDialog() else svc.performScrollDown()
            }

            VoiceActionType.SCROLL_UP -> {
                if (svc == null) showAccessibilityDisclosureDialog() else svc.performScrollUp()
            }

            VoiceActionType.RUN_LOCAL_MACRO -> {
                val macro = ProAutomationStorage.getGestureMacroById(this, cmd.localMacroId)
                if (macro == null) {
                    Toast.makeText(this, R.string.pro_err_macro_missing, Toast.LENGTH_SHORT).show()
                } else if (svc == null) {
                    showAccessibilityDisclosureDialog()
                } else {
                    ProAccessibilityService.playMacro(this, macro)
                }
            }

            VoiceActionType.WHATSAPP_SEND -> {
                if (svc == null) {
                    showAccessibilityDisclosureDialog()
                } else {
                    uiScope.launch {
                        val (ok, err) = svc.sendWhatsAppMessageSuspend(
                            cmd.contactPhone,
                            cmd.contactName,
                            cmd.messageText,
                        )
                        if (!ok && err != null) Toast.makeText(this@ProAutomationActivity, err, Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
    }

    private fun showVoiceCommandDialog(existing: VoiceCommand?) {
        val pad = (16 * resources.displayMetrics.density).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        val etName = EditText(this).apply { hint = getString(R.string.pro_field_name); setText(existing?.name ?: "") }
        val etPhrases = EditText(this).apply {
            hint = getString(R.string.pro_field_phrases)
            setText(existing?.triggerPhrases?.joinToString(", ") ?: "")
        }

        val actionTypes = VoiceActionType.entries
        val actionLabels = actionTypes.map {
            when (it) {
                VoiceActionType.OPEN_APP -> getString(R.string.pro_act_open_app)
                VoiceActionType.WHATSAPP_SEND -> getString(R.string.pro_act_whatsapp)
                VoiceActionType.RUN_LOCAL_MACRO -> getString(R.string.pro_act_run_macro)
                VoiceActionType.SCROLL_DOWN -> getString(R.string.pro_voice_act_scroll_down)
                VoiceActionType.SCROLL_UP -> getString(R.string.pro_voice_act_scroll_up)
            }
        }
        val spAction = Spinner(this).apply {
            adapter = ArrayAdapter(this@ProAutomationActivity, android.R.layout.simple_spinner_dropdown_item, actionLabels)
            setSelection(existing?.let { actionTypes.indexOf(it.actionType).coerceAtLeast(0) } ?: 0)
        }

        var chosenPkg = existing?.targetPackage ?: ""
        var chosenAppLabel = existing?.targetAppLabel ?: resolveAppLabel(chosenPkg)
        val btnPickApp = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            text = if (chosenPkg.isBlank()) getString(R.string.pro_btn_pick_single_app) else chosenAppLabel
            setOnClickListener {
                openSingleAppPicker { app ->
                    chosenPkg = app.packageName
                    chosenAppLabel = app.label
                    text = app.label
                }
            }
        }

        val etPhone = EditText(this).apply {
            hint = getString(R.string.pro_field_wa_phone)
            inputType = InputType.TYPE_CLASS_PHONE
            setText(existing?.contactPhone ?: "")
        }
        val etContact = EditText(this).apply {
            hint = getString(R.string.pro_field_wa_contact)
            setText(existing?.contactName ?: "")
        }
        val etMsg = EditText(this).apply {
            hint = getString(R.string.pro_field_wa_message)
            minLines = 2
            setText(existing?.messageText ?: "")
        }

        val macros = ProAutomationStorage.loadGestureMacros(this)
        val spMacro = Spinner(this).apply {
            val names = if (macros.isEmpty()) listOf(getString(R.string.pro_err_macro_missing)) else macros.map { it.name }
            adapter = ArrayAdapter(this@ProAutomationActivity, android.R.layout.simple_spinner_dropdown_item, names)
            val idx = macros.indexOfFirst { it.id == existing?.localMacroId }
            if (idx >= 0) setSelection(idx)
        }

        fun updateFieldVisibility(type: VoiceActionType) {
            btnPickApp.visibility = if (type == VoiceActionType.OPEN_APP) View.VISIBLE else View.GONE
            val isWa = type == VoiceActionType.WHATSAPP_SEND
            etPhone.visibility = if (isWa) View.VISIBLE else View.GONE
            etContact.visibility = if (isWa) View.VISIBLE else View.GONE
            etMsg.visibility = if (isWa) View.VISIBLE else View.GONE
            spMacro.visibility = if (type == VoiceActionType.RUN_LOCAL_MACRO) View.VISIBLE else View.GONE
        }
        spAction.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, pos: Int, id: Long) {
                updateFieldVisibility(actionTypes[pos])
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        updateFieldVisibility(actionTypes[spAction.selectedItemPosition])

        listOf(etName, etPhrases, spAction, btnPickApp, etPhone, etContact, etMsg, spMacro).forEach { box.addView(it) }

        MaterialAlertDialogBuilder(this)
            .setTitle(if (existing == null) R.string.pro_dlg_new_voice_cmd else R.string.pro_dlg_edit_voice_cmd)
            .setView(ScrollView(this).apply { addView(box) })
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_save) { _, _ ->
                val phrases = etPhrases.text.toString().split(',', '،', '\n').map { it.trim() }.filter { it.isNotEmpty() }
                if (phrases.isEmpty()) {
                    Toast.makeText(this, R.string.pro_err_phrases_required, Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                val type = actionTypes[spAction.selectedItemPosition]
                val name = etName.text.toString().trim().ifBlank { phrases.first() }
                val macroId = if (type == VoiceActionType.RUN_LOCAL_MACRO && macros.isNotEmpty()) {
                    macros[spMacro.selectedItemPosition].id
                } else {
                    ""
                }
                val saved = (existing ?: VoiceCommand(name = name, triggerPhrases = phrases)).copy(
                    name = name,
                    triggerPhrases = phrases,
                    actionType = type,
                    targetPackage = chosenPkg,
                    targetAppLabel = chosenAppLabel,
                    contactPhone = etPhone.text.toString().trim(),
                    contactName = etContact.text.toString().trim(),
                    messageText = etMsg.text.toString(),
                    localMacroId = macroId,
                )
                ProAutomationStorage.upsertVoiceCommand(this, saved)
            }
            .show()
    }

    // --- Tab 2: Schedule ---

    private fun renderScheduleWarnings() {
        val pm = getSystemService(PowerManager::class.java)
        val ignoring = pm?.isIgnoringBatteryOptimizations(packageName) ?: true
        bannerBatteryOpt.visibility = if (ignoring) View.GONE else View.VISIBLE
        bannerExactAlarm.visibility = if (TaskScheduler.canScheduleExactAlarms(this)) View.GONE else View.VISIBLE
    }

    @SuppressLint("BatteryLife")
    private fun requestIgnoreBatteryOptimizations() {
        try {
            val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                data = Uri.parse("package:$packageName")
            }
            startActivity(intent)
        } catch (_: Exception) {
            try {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            } catch (_: Exception) {
                startActivity(Intent(Settings.ACTION_SETTINGS))
            }
        }
    }

    private fun requestExactAlarmPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            try {
                startActivity(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:$packageName")))
            } catch (_: Exception) {
                startActivity(Intent(Settings.ACTION_SETTINGS))
            }
        }
    }

    private fun renderSchedulesList() {
        val tasks = ProAutomationStorage.loadScheduledTasks(this)
        tvSchedulesEmpty.visibility = if (tasks.isEmpty()) View.VISIBLE else View.GONE
        containerSchedules.removeAllViews()
        val dtFmt = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.getDefault())
        val timeFmt = SimpleDateFormat("HH:mm", Locale.US)

        for (task in tasks) {
            val view = layoutInflater.inflate(R.layout.item_pro_card, containerSchedules, false)
            view.findViewById<TextView>(R.id.tvProItemTitle).text = task.name

            val timeStr = String.format(Locale.US, "%02d:%02d", task.hour, task.minute)
            val repeatStr = when (task.repeat) {
                ScheduleRepeat.ONCE -> getString(R.string.pro_repeat_once)
                ScheduleRepeat.DAILY -> getString(R.string.pro_repeat_daily)
                ScheduleRepeat.WEEKLY_DAYS -> formatDaysShort(task.daysOfWeek)
            }
            val nextStr = if (task.enabled && task.nextTriggerAtMs > 0L) {
                "\n" + getString(R.string.pro_next_run, dtFmt.format(Date(task.nextTriggerAtMs)))
            } else {
                ""
            }
            val targetStr = when (task.actionType) {
                ScheduledActionType.WHATSAPP_SEND ->
                    "${getString(R.string.pro_act_whatsapp)} • ${task.contactName.ifBlank { task.contactPhone }}\n\"${task.messageText}\""
                ScheduledActionType.OPEN_APP ->
                    "${getString(R.string.pro_act_open_app)} • ${task.targetAppLabel.ifBlank { resolveAppLabel(task.targetPackage) }}"
                ScheduledActionType.RUN_LOCAL_MACRO ->
                    getString(R.string.pro_act_run_macro)
            }
            view.findViewById<TextView>(R.id.tvProItemSubtitle).text = "$timeStr ($repeatStr) — $targetStr$nextStr"

            val (statusRes, colorRes) = when (task.status) {
                ScheduledTaskStatus.UPCOMING -> R.string.pro_status_upcoming to R.color.status_waiting
                ScheduledTaskStatus.RUNNING -> R.string.pro_status_running to R.color.status_connecting
                ScheduledTaskStatus.COMPLETED -> R.string.pro_status_completed to R.color.status_connected
                ScheduledTaskStatus.FAILED -> R.string.pro_status_failed to R.color.status_error
            }
            val color = ContextCompat.getColor(this, colorRes)
            view.findViewById<View>(R.id.viewProItemBar).backgroundTintList = ColorStateList.valueOf(color)
            val tvStatus = view.findViewById<TextView>(R.id.tvProItemStatus)
            tvStatus.visibility = View.VISIBLE
            tvStatus.setTextColor(color)
            val errSuffix = if (task.status == ScheduledTaskStatus.FAILED && task.lastError.isNotBlank()) {
                " — ${task.lastError}"
            } else if (task.lastRunAtMs > 0L) {
                " (${timeFmt.format(Date(task.lastRunAtMs))})"
            } else {
                ""
            }
            tvStatus.text = getString(statusRes) + errSuffix

            val sw = view.findViewById<SwitchMaterial>(R.id.switchProItem)
            sw.visibility = View.VISIBLE
            sw.isChecked = task.enabled
            sw.setOnCheckedChangeListener { _, checked ->
                if (checked) {
                    TaskScheduler.scheduleTask(this, task.copy(enabled = true))
                } else {
                    TaskScheduler.cancelTask(this, task)
                    ProAutomationStorage.upsertScheduledTask(this, task.copy(enabled = false, nextTriggerAtMs = 0L))
                }
            }

            val btnTest = view.findViewById<MaterialButton>(R.id.btnProItemPrimary)
            btnTest.setText(R.string.pro_btn_test_now)
            btnTest.setOnClickListener {
                if (task.actionType != ScheduledActionType.OPEN_APP && !ProAccessibilityService.isConnected()) {
                    showAccessibilityDisclosureDialog()
                    return@setOnClickListener
                }
                Toast.makeText(this, R.string.pro_task_testing, Toast.LENGTH_SHORT).show()
                TaskScheduler.enqueueImmediateExecution(this, task.id, isTest = true)
            }

            view.findViewById<ImageButton>(R.id.btnProItemEdit).setOnClickListener { showScheduleTaskDialog(task) }
            view.findViewById<ImageButton>(R.id.btnProItemDelete).setOnClickListener {
                confirmDelete(task.name) {
                    TaskScheduler.cancelTask(this, task)
                    ProAutomationStorage.deleteScheduledTask(this, task.id)
                }
            }
            containerSchedules.addView(view)
        }
    }

    private fun showScheduleTaskDialog(existing: ScheduledTask?) {
        val nowCal = Calendar.getInstance()
        var selHour = existing?.hour ?: 4
        var selMinute = existing?.minute ?: 0
        var selYear = existing?.year ?: nowCal.get(Calendar.YEAR)
        var selMonth = existing?.month ?: nowCal.get(Calendar.MONTH)
        var selDay = existing?.dayOfMonth ?: nowCal.get(Calendar.DAY_OF_MONTH)
        if (existing == null) {
            val probe = Calendar.getInstance().apply {
                set(Calendar.HOUR_OF_DAY, selHour)
                set(Calendar.MINUTE, selMinute)
                set(Calendar.SECOND, 0)
            }
            if (probe.timeInMillis <= nowCal.timeInMillis) {
                probe.add(Calendar.DAY_OF_YEAR, 1)
                selYear = probe.get(Calendar.YEAR)
                selMonth = probe.get(Calendar.MONTH)
                selDay = probe.get(Calendar.DAY_OF_MONTH)
            }
        }

        val pad = (16 * resources.displayMetrics.density).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }

        val etName = EditText(this).apply { hint = getString(R.string.pro_field_name); setText(existing?.name ?: "") }
        val btnTime = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            text = getString(R.string.pro_pick_time_label, String.format(Locale.US, "%02d:%02d", selHour, selMinute))
            setOnClickListener {
                TimePickerDialog(this@ProAutomationActivity, { _, h, m ->
                    selHour = h
                    selMinute = m
                    text = getString(R.string.pro_pick_time_label, String.format(Locale.US, "%02d:%02d", h, m))
                }, selHour, selMinute, true).show()
            }
        }
        val btnDate = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            text = getString(R.string.pro_pick_date_label, String.format(Locale.US, "%04d-%02d-%02d", selYear, selMonth + 1, selDay))
            setOnClickListener {
                DatePickerDialog(this@ProAutomationActivity, { _, y, m, d ->
                    selYear = y
                    selMonth = m
                    selDay = d
                    text = getString(R.string.pro_pick_date_label, String.format(Locale.US, "%04d-%02d-%02d", y, m + 1, d))
                }, selYear, selMonth, selDay).show()
            }
        }

        val repeats = ScheduleRepeat.entries
        val repeatLabels = listOf(
            getString(R.string.pro_repeat_once),
            getString(R.string.pro_repeat_daily),
            getString(R.string.pro_repeat_weekly),
        )
        val spRepeat = Spinner(this).apply {
            adapter = ArrayAdapter(this@ProAutomationActivity, android.R.layout.simple_spinner_dropdown_item, repeatLabels)
            setSelection(existing?.let { repeats.indexOf(it.repeat).coerceAtLeast(0) } ?: 0)
        }

        val daysContainer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val dayPairs = listOf(
            Calendar.SUNDAY to getString(R.string.day_sun),
            Calendar.MONDAY to getString(R.string.day_mon),
            Calendar.TUESDAY to getString(R.string.day_tue),
            Calendar.WEDNESDAY to getString(R.string.day_wed),
            Calendar.THURSDAY to getString(R.string.day_thu),
            Calendar.FRIDAY to getString(R.string.day_fri),
            Calendar.SATURDAY to getString(R.string.day_sat),
        )
        val dayChecks = mutableMapOf<Int, CheckBox>()
        val selectedDays = existing?.daysOfWeek ?: emptySet()
        val row1 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val row2 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        dayPairs.forEachIndexed { idx, (calDay, label) ->
            val cb = CheckBox(this).apply {
                text = label
                textSize = 11.5f
                isChecked = calDay in selectedDays
            }
            dayChecks[calDay] = cb
            (if (idx < 4) row1 else row2).addView(cb)
        }
        daysContainer.addView(row1)
        daysContainer.addView(row2)

        val actions = ScheduledActionType.entries
        val actionLabels = listOf(
            getString(R.string.pro_act_whatsapp),
            getString(R.string.pro_act_open_app),
            getString(R.string.pro_act_run_macro),
        )
        val spAction = Spinner(this).apply {
            adapter = ArrayAdapter(this@ProAutomationActivity, android.R.layout.simple_spinner_dropdown_item, actionLabels)
            setSelection(existing?.let { actions.indexOf(it.actionType).coerceAtLeast(0) } ?: 0)
        }

        var chosenPkg = existing?.targetPackage ?: ""
        var chosenAppLabel = existing?.targetAppLabel ?: resolveAppLabel(chosenPkg)
        val btnPickApp = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            text = if (chosenPkg.isBlank()) getString(R.string.pro_btn_pick_single_app) else chosenAppLabel
            setOnClickListener {
                openSingleAppPicker { app ->
                    chosenPkg = app.packageName
                    chosenAppLabel = app.label
                    text = app.label
                }
            }
        }

        val etPhone = EditText(this).apply {
            hint = getString(R.string.pro_field_wa_phone)
            inputType = InputType.TYPE_CLASS_PHONE
            setText(existing?.contactPhone ?: "")
        }
        val etContact = EditText(this).apply {
            hint = getString(R.string.pro_field_wa_contact)
            setText(existing?.contactName ?: "")
        }
        val etMsg = EditText(this).apply {
            hint = getString(R.string.pro_field_fixed_message)
            minLines = 3
            setText(existing?.messageText ?: "")
        }
        val tvMsgHint = TextView(this).apply {
            setText(R.string.pro_field_fixed_message_hint)
            setTextColor(ContextCompat.getColor(this@ProAutomationActivity, R.color.text_muted))
            textSize = 11f
        }

        val macros = ProAutomationStorage.loadGestureMacros(this)
        val spMacro = Spinner(this).apply {
            val names = if (macros.isEmpty()) listOf(getString(R.string.pro_err_macro_missing)) else macros.map { it.name }
            adapter = ArrayAdapter(this@ProAutomationActivity, android.R.layout.simple_spinner_dropdown_item, names)
            val idx = macros.indexOfFirst { it.id == existing?.localMacroId }
            if (idx >= 0) setSelection(idx)
        }

        fun updateVisibility() {
            val rep = repeats[spRepeat.selectedItemPosition]
            btnDate.visibility = if (rep == ScheduleRepeat.ONCE) View.VISIBLE else View.GONE
            daysContainer.visibility = if (rep == ScheduleRepeat.WEEKLY_DAYS) View.VISIBLE else View.GONE
            val act = actions[spAction.selectedItemPosition]
            val isWa = act == ScheduledActionType.WHATSAPP_SEND
            etPhone.visibility = if (isWa) View.VISIBLE else View.GONE
            etContact.visibility = if (isWa) View.VISIBLE else View.GONE
            etMsg.visibility = if (isWa) View.VISIBLE else View.GONE
            tvMsgHint.visibility = if (isWa) View.VISIBLE else View.GONE
            btnPickApp.visibility = if (act == ScheduledActionType.OPEN_APP) View.VISIBLE else View.GONE
            spMacro.visibility = if (act == ScheduledActionType.RUN_LOCAL_MACRO) View.VISIBLE else View.GONE
        }
        val itemListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, pos: Int, id: Long) = updateVisibility()
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        spRepeat.onItemSelectedListener = itemListener
        spAction.onItemSelectedListener = itemListener
        updateVisibility()

        listOf(etName, btnTime, spRepeat, btnDate, daysContainer, spAction, btnPickApp, etPhone, etContact, etMsg, tvMsgHint, spMacro)
            .forEach { box.addView(it) }

        MaterialAlertDialogBuilder(this)
            .setTitle(if (existing == null) R.string.pro_dlg_new_schedule else R.string.pro_dlg_edit_schedule)
            .setView(ScrollView(this).apply { addView(box) })
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_save) { _, _ ->
                val rep = repeats[spRepeat.selectedItemPosition]
                val act = actions[spAction.selectedItemPosition]
                val name = etName.text.toString().trim().ifBlank {
                    String.format(Locale.US, "%02d:%02d", selHour, selMinute)
                }
                val days = dayChecks.filterValues { it.isChecked }.keys
                val macroId = if (act == ScheduledActionType.RUN_LOCAL_MACRO && macros.isNotEmpty()) {
                    macros[spMacro.selectedItemPosition].id
                } else {
                    ""
                }
                // Preserve exact user message text verbatim (never inject current time).
                val draft = (existing ?: ScheduledTask(name = name)).copy(
                    name = name,
                    hour = selHour,
                    minute = selMinute,
                    year = selYear,
                    month = selMonth,
                    dayOfMonth = selDay,
                    repeat = rep,
                    daysOfWeek = days,
                    actionType = act,
                    targetPackage = chosenPkg,
                    targetAppLabel = chosenAppLabel,
                    contactPhone = etPhone.text.toString().trim(),
                    contactName = etContact.text.toString().trim(),
                    messageText = etMsg.text.toString(),
                    localMacroId = macroId,
                    enabled = true,
                )
                TaskScheduler.scheduleTask(this, draft)
                Toast.makeText(this, R.string.pro_toast_saved, Toast.LENGTH_SHORT).show()
            }
            .show()
    }

    private fun formatDaysShort(days: Set<Int>): String {
        if (days.isEmpty()) return getString(R.string.pro_repeat_daily)
        val map = mapOf(
            Calendar.SUNDAY to getString(R.string.day_sun),
            Calendar.MONDAY to getString(R.string.day_mon),
            Calendar.TUESDAY to getString(R.string.day_tue),
            Calendar.WEDNESDAY to getString(R.string.day_wed),
            Calendar.THURSDAY to getString(R.string.day_thu),
            Calendar.FRIDAY to getString(R.string.day_fri),
            Calendar.SATURDAY to getString(R.string.day_sat),
        )
        return days.sorted().mapNotNull { map[it] }.joinToString(", ")
    }

    // --- Installed Launchable Apps Picker ---

    private fun loadLaunchableApps(): List<InstalledApp> {
        val pm = packageManager
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val resolved = pm.queryIntentActivities(intent, 0)
        return resolved.mapNotNull { ri ->
            val pkg = ri.activityInfo?.packageName ?: return@mapNotNull null
            if (pkg == packageName) return@mapNotNull null
            val label = ri.loadLabel(pm)?.toString()?.trim().orEmpty().ifBlank { pkg }
            InstalledApp(label, pkg)
        }.distinctBy { it.packageName }.sortedBy { it.label.lowercase(Locale.getDefault()) }
    }

    private fun resolveAppLabel(pkg: String): String {
        if (pkg.isBlank()) return ""
        return try {
            val ai = packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(ai).toString()
        } catch (_: Exception) {
            pkg
        }
    }

    private fun openMultiAppPicker() {
        uiScope.launch {
            val apps = cachedLaunchableApps ?: withContext(Dispatchers.IO) { loadLaunchableApps() }.also {
                cachedLaunchableApps = it
            }
            if (isFinishing || isDestroyed) return@launch
            showMultiAppPickerDialog(apps)
        }
    }

    private fun showMultiAppPickerDialog(apps: List<InstalledApp>) {
        val chosen = selectedScrollPackages.toMutableSet()
        val pad = (14 * resources.displayMetrics.density).toInt()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        val etSearch = EditText(this).apply { hint = getString(R.string.pro_search_apps) }
        val listLayout = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        fun render(query: String) {
            val q = query.trim().lowercase(Locale.getDefault())
            listLayout.removeAllViews()
            val filtered = if (q.isEmpty()) apps else apps.filter {
                it.label.lowercase(Locale.getDefault()).contains(q) || it.packageName.lowercase(Locale.US).contains(q)
            }
            for (app in filtered) {
                val cb = CheckBox(this).apply {
                    text = "${app.label}\n${app.packageName}"
                    textSize = 12.5f
                    isChecked = app.packageName in chosen
                    setOnCheckedChangeListener { _, isChecked ->
                        if (isChecked) chosen.add(app.packageName) else chosen.remove(app.packageName)
                    }
                }
                listLayout.addView(cb)
            }
        }
        render("")
        etSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = render(s?.toString().orEmpty())
            override fun afterTextChanged(s: Editable?) {}
        })

        val scroll = ScrollView(this).apply {
            addView(listLayout)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                (340 * resources.displayMetrics.density).toInt(),
            )
        }
        root.addView(etSearch)
        root.addView(scroll)

        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.pro_btn_pick_apps)
            .setView(root)
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_done) { _, _ ->
                val wasEmpty = selectedScrollPackages.isEmpty()
                selectedScrollPackages = chosen.toMutableList()
                // Auto-enable voice scrolling when the user selects apps so it works immediately.
                if (wasEmpty && selectedScrollPackages.isNotEmpty() && !switchVoiceScroll.isChecked) {
                    isHydratingVoice = true
                    switchVoiceScroll.isChecked = true
                    isHydratingVoice = false
                }
                renderSelectedScrollAppsLabel()
                saveVoiceScrollConfig(silent = true, reloadIfRunning = true)
            }
            .show()
    }

    private fun openSingleAppPicker(onPicked: (InstalledApp) -> Unit) {
        uiScope.launch {
            val apps = cachedLaunchableApps ?: withContext(Dispatchers.IO) { loadLaunchableApps() }.also {
                cachedLaunchableApps = it
            }
            if (isFinishing || isDestroyed) return@launch
            val labels = apps.map { "${it.label} (${it.packageName})" }.toTypedArray()
            MaterialAlertDialogBuilder(this@ProAutomationActivity)
                .setTitle(R.string.pro_btn_pick_single_app)
                .setItems(labels) { _, which -> onPicked(apps[which]) }
                .setNegativeButton(R.string.btn_cancel, null)
                .show()
        }
    }

    private fun confirmDelete(name: String, onConfirm: () -> Unit) {
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.btn_delete)
            .setMessage(getString(R.string.pro_confirm_delete, name))
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_delete) { _, _ -> onConfirm() }
            .show()
    }
}
