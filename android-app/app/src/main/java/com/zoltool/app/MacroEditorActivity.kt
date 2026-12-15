package com.zoltool.app

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.AutoCompleteTextView
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.button.MaterialButton
import com.google.android.material.button.MaterialButtonToggleGroup
import com.google.android.material.card.MaterialCardView
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import java.util.UUID
import kotlin.math.roundToInt

class MacroEditorActivity : AppCompatActivity(), BluetoothBridgeClient.Listener {

    companion object {
        const val EXTRA_MACRO_ID = "extra_macro_id"
    }

    private lateinit var tvEditorTitle: TextView
    private lateinit var btnDeleteCurrent: ImageButton
    private lateinit var layoutPickingBanner: View
    private lateinit var tvPickingBanner: TextView
    private lateinit var btnStopRecordingBanner: MaterialButton
    private lateinit var etMacroName: TextInputEditText
    private lateinit var switchPinOverlay: SwitchMaterial
    private lateinit var layoutColorSwatches: LinearLayout
    private lateinit var toggleGroupMode: MaterialButtonToggleGroup
    private lateinit var tvTotalDelay: TextView
    private lateinit var btnAddStep: MaterialButton
    private lateinit var btnRecordOnLaptop: MaterialButton
    private lateinit var btnPickMultiOnLaptop: MaterialButton
    private lateinit var rvSteps: RecyclerView

    private lateinit var stepsAdapter: StepsAdapter
    private val steps = mutableListOf<MacroStep>()

    private var editingMacroId: String? = null
    private var selectedColorHex: String = MACRO_COLOR_PALETTE.first()
    private var currentMode: ButtonMode = ButtonMode.SINGLE

    private var pickingStepIndex: Int? = null
    private var pickingRequestId: String? = null
    private var recordingRequestId: String? = null
    private var recordingMode: String? = null // "live" | "pick"

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(ThemeAndLocaleHelper.wrapActivityContext(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeAndLocaleHelper.applyNightMode(ThemeAndLocaleHelper.getSavedTheme(this))
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_macro_editor)
        ThemeAndLocaleHelper.syncSystemBars(this)

        window.decorView.layoutDirection = if (ThemeAndLocaleHelper.isRtl(this)) {
            View.LAYOUT_DIRECTION_RTL
        } else {
            View.LAYOUT_DIRECTION_LTR
        }

        tvEditorTitle = findViewById(R.id.tvEditorTitle)
        btnDeleteCurrent = findViewById(R.id.btnDeleteCurrent)
        layoutPickingBanner = findViewById(R.id.layoutPickingBanner)
        tvPickingBanner = findViewById(R.id.tvPickingBanner)
        btnStopRecordingBanner = findViewById(R.id.btnStopRecordingBanner)
        etMacroName = findViewById(R.id.etMacroName)
        switchPinOverlay = findViewById(R.id.switchPinOverlay)
        layoutColorSwatches = findViewById(R.id.layoutColorSwatches)
        toggleGroupMode = findViewById(R.id.toggleGroupMode)
        tvTotalDelay = findViewById(R.id.tvTotalDelay)
        btnAddStep = findViewById(R.id.btnAddStep)
        btnRecordOnLaptop = findViewById(R.id.btnRecordOnLaptop)
        btnPickMultiOnLaptop = findViewById(R.id.btnPickMultiOnLaptop)
        rvSteps = findViewById(R.id.rvSteps)

        val macroId = intent.getStringExtra(EXTRA_MACRO_ID)
        val existing = if (!macroId.isNullOrBlank()) MacroStorage.getMacroById(this, macroId) else null

        if (existing != null) {
            editingMacroId = existing.id
            tvEditorTitle.setText(R.string.editor_title_edit)
            btnDeleteCurrent.visibility = View.VISIBLE
            etMacroName.setText(existing.name)
            switchPinOverlay.isChecked = existing.showOnOverlay
            selectedColorHex = existing.colorHex
            currentMode = existing.mode
            steps.addAll(existing.steps)
        } else {
            tvEditorTitle.setText(R.string.editor_title_new)
            btnDeleteCurrent.visibility = View.GONE
            switchPinOverlay.isChecked = true
            selectedColorHex = MACRO_COLOR_PALETTE.first()
            currentMode = ButtonMode.MACRO
            steps.add(MacroStep())
        }

        if (steps.isEmpty()) {
            steps.add(MacroStep())
        }

        renderColorSwatches()

        toggleGroupMode.check(
            if (currentMode == ButtonMode.MACRO) R.id.btnModeMulti else R.id.btnModeSingle,
        )
        toggleGroupMode.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            val newMode = if (checkedId == R.id.btnModeMulti) ButtonMode.MACRO else ButtonMode.SINGLE
            if (newMode != currentMode) {
                currentMode = newMode
                if (currentMode == ButtonMode.SINGLE && steps.size > 1) {
                    val first = steps.first()
                    steps.clear()
                    steps.add(first)
                }
                applyModeVisibility()
                stepsAdapter.notifyDataSetChanged()
                updateTotalDelayLabel()
            }
        }

        stepsAdapter = StepsAdapter()
        rvSteps.layoutManager = LinearLayoutManager(this)
        rvSteps.itemAnimator = null
        rvSteps.adapter = stepsAdapter

        applyModeVisibility()
        updateTotalDelayLabel()

        findViewById<View>(R.id.btnBack).setOnClickListener { finish() }

        btnDeleteCurrent.setOnClickListener {
            val id = editingMacroId ?: return@setOnClickListener
            val label = etMacroName.text?.toString()?.trim().orEmpty().ifBlank { existing?.name ?: "" }
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.delete_macro_title)
                .setMessage(getString(R.string.delete_macro_msg, label))
                .setPositiveButton(R.string.btn_delete) { _, _ ->
                    val updated = MacroStorage.deleteMacro(this, id)
                    BluetoothBridgeClient.sendSyncMacros(updated, mode = "replace")
                    setResult(RESULT_OK)
                    finish()
                }
                .setNegativeButton(R.string.btn_cancel, null)
                .show()
        }

        btnStopRecordingBanner.setOnClickListener {
            val req = recordingRequestId
            if (req != null) {
                BluetoothBridgeClient.sendStopRecording(req, cancel = false)
            }
        }

        findViewById<View>(R.id.btnCancelPicking).setOnClickListener {
            cancelRemoteCapture(notifyRemote = true)
        }

        btnRecordOnLaptop.setOnClickListener {
            startRemoteRecording("live")
        }

        btnPickMultiOnLaptop.setOnClickListener {
            startRemoteRecording("pick")
        }

        btnAddStep.setOnClickListener {
            steps.add(MacroStep(type = ActionType.CLICK, delayMs = 1000L))
            stepsAdapter.notifyItemInserted(steps.lastIndex)
            stepsAdapter.notifyItemRangeChanged(0, steps.size)
            updateTotalDelayLabel()
        }

        findViewById<View>(R.id.btnTestMacro).setOnClickListener {
            val draft = buildMacroOrWarn(requireName = false) ?: return@setOnClickListener
            if (!BluetoothBridgeClient.lastStatus.isConnected) {
                Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            BluetoothBridgeClient.sendRunMacro(draft)
            Toast.makeText(this, R.string.overlay_sent, Toast.LENGTH_SHORT).show()
        }

        findViewById<View>(R.id.btnSaveMacro).setOnClickListener {
            val macro = buildMacroOrWarn(requireName = true) ?: return@setOnClickListener
            val all = MacroStorage.upsertMacro(this, macro)
            BluetoothBridgeClient.sendSyncMacros(all, mode = "replace")
            Toast.makeText(this, R.string.toast_macro_saved, Toast.LENGTH_SHORT).show()
            setResult(RESULT_OK)
            finish()
        }
    }

    override fun onStart() {
        super.onStart()
        BluetoothBridgeClient.addListener(this)
    }

    override fun onStop() {
        BluetoothBridgeClient.removeListener(this)
        super.onStop()
    }

    override fun onDestroy() {
        if (pickingStepIndex != null) {
            BluetoothBridgeClient.sendCancelPickCoordinate()
        }
        if (recordingRequestId != null) {
            BluetoothBridgeClient.sendStopRecording(recordingRequestId, cancel = true)
        }
        super.onDestroy()
    }

    private fun applyModeVisibility() {
        val isMulti = currentMode == ButtonMode.MACRO
        btnAddStep.visibility = if (isMulti) View.VISIBLE else View.GONE
        tvTotalDelay.visibility = if (isMulti) View.VISIBLE else View.GONE
    }

    private fun updateTotalDelayLabel() {
        val totalMs = steps.sumOf { it.delayMs.coerceAtLeast(0L) }
        tvTotalDelay.text = getString(R.string.total_delay_label, formatDurationShort(totalMs, this))
    }

    private fun renderColorSwatches() {
        layoutColorSwatches.removeAllViews()
        val density = resources.displayMetrics.density
        val sizePx = (30 * density).roundToInt()
        val marginPx = (8 * density).roundToInt()
        val strokePx = (3 * density).roundToInt()
        val ringColor = ContextCompat.getColor(this, R.color.text_primary)

        for (hex in MACRO_COLOR_PALETTE) {
            val selected = hex.equals(selectedColorHex, ignoreCase = true)
            val swatch = View(this).apply {
                layoutParams = LinearLayout.LayoutParams(sizePx, sizePx).apply {
                    marginEnd = marginPx
                }
                background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(Color.parseColor(hex))
                    if (selected) {
                        setStroke(strokePx, ringColor)
                    }
                }
                setOnClickListener {
                    selectedColorHex = hex
                    renderColorSwatches()
                }
            }
            layoutColorSwatches.addView(swatch)
        }
    }

    private fun startPicking(stepIndex: Int) {
        if (!BluetoothBridgeClient.lastStatus.isConnected) {
            Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            return
        }
        cancelRemoteCapture(notifyRemote = true)
        val reqId = BluetoothBridgeClient.sendPickCoordinate(stepIndex)
        if (reqId == null) {
            Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            return
        }
        pickingStepIndex = stepIndex
        pickingRequestId = reqId
        tvPickingBanner.text = getString(R.string.picking_banner, stepIndex + 1)
        btnStopRecordingBanner.visibility = View.GONE
        layoutPickingBanner.visibility = View.VISIBLE
        stepsAdapter.notifyDataSetChanged()
    }

    private fun startRemoteRecording(mode: String) {
        if (!BluetoothBridgeClient.lastStatus.isConnected) {
            Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            return
        }
        cancelRemoteCapture(notifyRemote = true)
        val reqId = BluetoothBridgeClient.sendStartRecording(mode)
        if (reqId == null) {
            Toast.makeText(this, R.string.err_not_connected, Toast.LENGTH_SHORT).show()
            return
        }
        recordingRequestId = reqId
        recordingMode = mode
        tvPickingBanner.text = if (mode == "pick") {
            getString(R.string.picking_multi_banner, 0)
        } else {
            getString(R.string.recording_banner, 0)
        }
        btnStopRecordingBanner.visibility = View.VISIBLE
        layoutPickingBanner.visibility = View.VISIBLE
    }

    private fun cancelRemoteCapture(notifyRemote: Boolean) {
        val wasPicking = pickingStepIndex != null
        val activeRec = recordingRequestId
        pickingStepIndex = null
        pickingRequestId = null
        recordingRequestId = null
        recordingMode = null
        btnStopRecordingBanner.visibility = View.GONE
        layoutPickingBanner.visibility = View.GONE
        if (notifyRemote) {
            if (wasPicking) BluetoothBridgeClient.sendCancelPickCoordinate()
            if (activeRec != null) BluetoothBridgeClient.sendStopRecording(activeRec, cancel = true)
        }
        stepsAdapter.notifyDataSetChanged()
    }

    private fun buildMacroOrWarn(requireName: Boolean): CustomMacro? {
        val rawName = etMacroName.text?.toString()?.trim().orEmpty()
        if (requireName && rawName.isEmpty()) {
            etMacroName.error = getString(R.string.err_macro_name_required)
            etMacroName.requestFocus()
            return null
        }
        if (steps.isEmpty()) {
            Toast.makeText(this, R.string.err_macro_steps_required, Toast.LENGTH_SHORT).show()
            return null
        }
        val finalSteps = if (currentMode == ButtonMode.SINGLE) listOf(steps.first()) else steps.toList()
        return CustomMacro(
            id = editingMacroId ?: UUID.randomUUID().toString(),
            name = rawName.ifBlank { "Test Macro" },
            colorHex = selectedColorHex,
            showOnOverlay = switchPinOverlay.isChecked,
            mode = if (currentMode == ButtonMode.MACRO || finalSteps.size > 1) ButtonMode.MACRO else ButtonMode.SINGLE,
            steps = finalSteps,
            updatedAt = System.currentTimeMillis(),
        )
    }

    // BluetoothBridgeClient.Listener
    override fun onCoordinatePicked(coordinate: PickedCoordinate) {
        val targetIdx = pickingStepIndex ?: coordinate.stepIndex
        if (targetIdx !in steps.indices) {
            cancelRemoteCapture(notifyRemote = false)
            return
        }
        if (pickingRequestId != null && coordinate.requestId != null && pickingRequestId != coordinate.requestId) {
            return
        }
        val current = steps[targetIdx]
        steps[targetIdx] = current.copy(x = coordinate.x, y = coordinate.y)
        pickingStepIndex = null
        pickingRequestId = null
        layoutPickingBanner.visibility = View.GONE
        stepsAdapter.notifyItemChanged(targetIdx)
        Toast.makeText(
            this,
            getString(R.string.toast_coord_picked, coordinate.x, coordinate.y, targetIdx + 1),
            Toast.LENGTH_SHORT,
        ).show()
    }

    override fun onPickerCancelled(reason: String) {
        if (pickingStepIndex != null) {
            cancelRemoteCapture(notifyRemote = false)
            Toast.makeText(this, R.string.toast_picker_cancelled, Toast.LENGTH_SHORT).show()
        }
    }

    override fun onRecordingStatus(status: RecordingStatus) {
        if (recordingRequestId != null && status.requestId != null && recordingRequestId != status.requestId) {
            return
        }
        if (status.isActive) {
            val isPick = status.mode == "pick" || status.state == "picking"
            tvPickingBanner.text = if (isPick) {
                getString(R.string.picking_multi_banner, status.stepCount)
            } else {
                getString(R.string.recording_banner, status.stepCount)
            }
            btnStopRecordingBanner.visibility = View.VISIBLE
            layoutPickingBanner.visibility = View.VISIBLE
        } else if (recordingRequestId != null) {
            cancelRemoteCapture(notifyRemote = false)
            val msg = status.message.ifBlank { getString(R.string.toast_recording_cancelled) }
            Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
        }
    }

    override fun onRecordingCompleted(result: RecordedStepsResult) {
        if (recordingRequestId != null && result.requestId != null && recordingRequestId != result.requestId) {
            return
        }
        cancelRemoteCapture(notifyRemote = false)
        if (result.steps.isEmpty()) {
            Toast.makeText(this, R.string.toast_recording_empty, Toast.LENGTH_SHORT).show()
            return
        }
        // Replace untouched default (0, 0) step when importing freshly captured steps.
        if (steps.size == 1 &&
            steps[0].type == ActionType.CLICK &&
            steps[0].x == 0 &&
            steps[0].y == 0 &&
            steps[0].delayMs == 0L
        ) {
            steps.clear()
        }
        steps.addAll(result.steps)
        if (steps.size > 1 && currentMode != ButtonMode.MACRO) {
            currentMode = ButtonMode.MACRO
            toggleGroupMode.check(R.id.btnModeMulti)
            applyModeVisibility()
        }
        stepsAdapter.notifyDataSetChanged()
        updateTotalDelayLabel()
        Toast.makeText(
            this,
            getString(R.string.toast_recording_imported, result.steps.size),
            Toast.LENGTH_SHORT,
        ).show()
    }

    private inner class StepsAdapter : RecyclerView.Adapter<StepsAdapter.StepViewHolder>() {

        private val actionTypes = ActionType.entries.toList()

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): StepViewHolder {
            val view = LayoutInflater.from(parent.context)
                .inflate(R.layout.item_macro_step, parent, false)
            return StepViewHolder(view)
        }

        override fun getItemCount(): Int = steps.size

        override fun onBindViewHolder(holder: StepViewHolder, position: Int) {
            holder.bind(steps[position], position)
        }

        inner class StepViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
            private val cardRoot: MaterialCardView = itemView.findViewById(R.id.cardStepRoot)
            private val tvStepNumber: TextView = itemView.findViewById(R.id.tvStepNumber)
            private val layoutStepControls: View = itemView.findViewById(R.id.layoutStepControls)
            private val btnUp: ImageButton = itemView.findViewById(R.id.btnStepUp)
            private val btnDown: ImageButton = itemView.findViewById(R.id.btnStepDown)
            private val btnDuplicate: ImageButton = itemView.findViewById(R.id.btnStepDuplicate)
            private val btnDelete: ImageButton = itemView.findViewById(R.id.btnStepDelete)
            private val actActionType: AutoCompleteTextView = itemView.findViewById(R.id.actActionType)
            private val layoutCoordinates: View = itemView.findViewById(R.id.layoutCoordinates)
            private val etCoordX: TextInputEditText = itemView.findViewById(R.id.etCoordX)
            private val etCoordY: TextInputEditText = itemView.findViewById(R.id.etCoordY)
            private val btnPickPoint: MaterialButton = itemView.findViewById(R.id.btnPickPoint)
            private val tilStepText: TextInputLayout = itemView.findViewById(R.id.tilStepText)
            private val etStepText: TextInputEditText = itemView.findViewById(R.id.etStepText)
            private val layoutScroll: View = itemView.findViewById(R.id.layoutScroll)
            private val etScrollDx: TextInputEditText = itemView.findViewById(R.id.etScrollDx)
            private val etScrollDy: TextInputEditText = itemView.findViewById(R.id.etScrollDy)
            private val etDelayMinutes: TextInputEditText = itemView.findViewById(R.id.etDelayMinutes)
            private val etDelaySeconds: TextInputEditText = itemView.findViewById(R.id.etDelaySeconds)

            private var xWatcher: TextWatcher? = null
            private var yWatcher: TextWatcher? = null
            private var textWatcher: TextWatcher? = null
            private var dxWatcher: TextWatcher? = null
            private var dyWatcher: TextWatcher? = null
            private var minWatcher: TextWatcher? = null
            private var secWatcher: TextWatcher? = null

            private fun attachSimpleWatcher(
                editText: TextInputEditText,
                previous: TextWatcher?,
                value: String,
                onChanged: (Int, String) -> Unit,
            ): TextWatcher {
                previous?.let { editText.removeTextChangedListener(it) }
                if (editText.text?.toString() != value) {
                    editText.setText(value)
                }
                val watcher = object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                    override fun afterTextChanged(s: Editable?) {
                        val pos = bindingAdapterPosition
                        if (pos in steps.indices) {
                            onChanged(pos, s?.toString().orEmpty())
                        }
                    }
                }
                editText.addTextChangedListener(watcher)
                return watcher
            }

            private fun updateFieldVisibility(type: ActionType) {
                layoutCoordinates.visibility = if (type.supportsCoordinates()) View.VISIBLE else View.GONE
                tilStepText.visibility = if (type.supportsText()) View.VISIBLE else View.GONE
                if (type == ActionType.HOTKEY) {
                    tilStepText.hint = getString(R.string.hint_hotkey_value)
                } else {
                    tilStepText.hint = getString(R.string.hint_text_value)
                }
                layoutScroll.visibility = if (type.supportsScroll()) View.VISIBLE else View.GONE
            }

            fun bind(step: MacroStep, position: Int) {
                val isMulti = currentMode == ButtonMode.MACRO
                tvStepNumber.text = getString(R.string.step_header, position + 1)
                layoutStepControls.visibility = if (isMulti) View.VISIBLE else View.GONE

                val isPickingThis = pickingStepIndex == position
                cardRoot.strokeColor = ContextCompat.getColor(
                    this@MacroEditorActivity,
                    if (isPickingThis) R.color.color_accent else R.color.border_subtle,
                )
                cardRoot.strokeWidth = ((if (isPickingThis) 2f else 1f) * resources.displayMetrics.density).roundToInt()

                btnUp.isEnabled = position > 0
                btnUp.alpha = if (position > 0) 1f else 0.35f
                btnDown.isEnabled = position < steps.lastIndex
                btnDown.alpha = if (position < steps.lastIndex) 1f else 0.35f
                btnDelete.isEnabled = steps.size > 1
                btnDelete.alpha = if (steps.size > 1) 1f else 0.35f

                btnUp.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos > 0 && pos in steps.indices) {
                        val item = steps.removeAt(pos)
                        steps.add(pos - 1, item)
                        notifyDataSetChanged()
                    }
                }
                btnDown.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos in 0 until steps.lastIndex) {
                        val item = steps.removeAt(pos)
                        steps.add(pos + 1, item)
                        notifyDataSetChanged()
                    }
                }
                btnDuplicate.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos in steps.indices) {
                        val copy = steps[pos].copy(id = UUID.randomUUID().toString())
                        steps.add(pos + 1, copy)
                        notifyDataSetChanged()
                        updateTotalDelayLabel()
                    }
                }
                btnDelete.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos in steps.indices && steps.size > 1) {
                        steps.removeAt(pos)
                        if (pickingStepIndex == pos) {
                            cancelRemoteCapture(notifyRemote = true)
                        }
                        notifyDataSetChanged()
                        updateTotalDelayLabel()
                    }
                }

                val labels = actionTypes.map { getString(it.labelRes) }
                val dropdownAdapter = ArrayAdapter(
                    this@MacroEditorActivity,
                    android.R.layout.simple_dropdown_item_1line,
                    labels,
                )
                actActionType.setAdapter(dropdownAdapter)
                actActionType.setText(getString(step.type.labelRes), false)
                actActionType.setOnItemClickListener { _, _, which, _ ->
                    val pos = bindingAdapterPosition
                    if (pos in steps.indices && which in actionTypes.indices) {
                        val chosen = actionTypes[which]
                        steps[pos] = steps[pos].copy(type = chosen)
                        updateFieldVisibility(chosen)
                    }
                }

                updateFieldVisibility(step.type)

                xWatcher = attachSimpleWatcher(etCoordX, xWatcher, step.x.toString()) { pos, text ->
                    steps[pos] = steps[pos].copy(x = text.toIntOrNull() ?: 0)
                }
                yWatcher = attachSimpleWatcher(etCoordY, yWatcher, step.y.toString()) { pos, text ->
                    steps[pos] = steps[pos].copy(y = text.toIntOrNull() ?: 0)
                }
                textWatcher = attachSimpleWatcher(etStepText, textWatcher, step.text) { pos, text ->
                    steps[pos] = steps[pos].copy(text = text)
                }
                dxWatcher = attachSimpleWatcher(etScrollDx, dxWatcher, step.scrollDx.toString()) { pos, text ->
                    steps[pos] = steps[pos].copy(scrollDx = text.toIntOrNull() ?: 0)
                }
                dyWatcher = attachSimpleWatcher(etScrollDy, dyWatcher, step.scrollDy.toString()) { pos, text ->
                    steps[pos] = steps[pos].copy(scrollDy = text.toIntOrNull() ?: 0)
                }

                val (initMin, initSec) = splitDelayMs(step.delayMs)
                minWatcher = attachSimpleWatcher(etDelayMinutes, minWatcher, initMin.toString()) { pos, text ->
                    val mins = text.toIntOrNull()?.coerceIn(0, 720) ?: 0
                    val curSec = etDelaySeconds.text?.toString()?.replace(',', '.')?.toDoubleOrNull() ?: 0.0
                    steps[pos] = steps[pos].copy(delayMs = combineDelayMs(mins, curSec))
                    updateTotalDelayLabel()
                }
                secWatcher = attachSimpleWatcher(etDelaySeconds, secWatcher, formatSecondsField(initSec)) { pos, text ->
                    val secs = text.replace(',', '.').toDoubleOrNull()?.coerceIn(0.0, 3600.0) ?: 0.0
                    val curMin = etDelayMinutes.text?.toString()?.toIntOrNull()?.coerceIn(0, 720) ?: 0
                    steps[pos] = steps[pos].copy(delayMs = combineDelayMs(curMin, secs))
                    updateTotalDelayLabel()
                }

                btnPickPoint.setOnClickListener {
                    val pos = bindingAdapterPosition
                    if (pos in steps.indices) {
                        startPicking(pos)
                    }
                }
            }
        }
    }
}
