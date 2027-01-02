package com.zoltool.app

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothSocket
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.IOException
import java.io.InputStreamReader
import java.io.OutputStream
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.min
import kotlin.math.pow
import kotlin.random.Random

/**
 * Direct Bluetooth Classic SPP (RFCOMM) client communicating exclusively with ZolTool Desktop.
 * Uses the standard SPP UUID (00001101-0000-1000-8000-00805F9B34FB), newline-delimited JSON
 * framing, mandatory 4–6 digit PIN authentication, exponential-backoff auto-reconnect, and
 * loop-free bidirectional macro synchronization.
 */
object BluetoothBridgeClient {
    val SPP_UUID: UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
    private const val PING_INTERVAL_MS = 15_000L
    private const val INBOUND_IDLE_TIMEOUT_MS = 50_000L
    private const val AUTH_TIMEOUT_MS = 20_000L
    private val PIN_REGEX = Regex("^\\d{4,6}$")
    private val MAC_REGEX = Regex("^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")

    enum class ConnectionState {
        DISCONNECTED,
        CONNECTING,
        AUTHENTICATING,
        CONNECTED,
        AUTH_ERROR,
        ERROR,
    }

    data class StatusSnapshot(
        val state: ConnectionState = ConnectionState.DISCONNECTED,
        val desktopName: String? = null,
        val desktopVersion: String? = null,
        val desktopDeviceId: String? = null,
        val errorMessage: String? = null,
        val peerLabel: String? = null,
    ) {
        val isActive: Boolean
            get() = state == ConnectionState.CONNECTED ||
                state == ConnectionState.CONNECTING ||
                state == ConnectionState.AUTHENTICATING

        val isConnected: Boolean
            get() = state == ConnectionState.CONNECTED
    }

    data class PairedDevice(
        val name: String,
        val address: String,
    )

    data class CopiedPhoneCandidate(
        val phone: String,
        val raw: String,
        val bbox: List<Int>? = null,
    )

    interface Listener {
        fun onStatusChanged(snapshot: StatusSnapshot) {}
        fun onRemoteEditFocus(requestId: String) {}
        fun onCoordinatePicked(coordinate: PickedCoordinate) {}
        fun onPickerCancelled(reason: String) {}
        fun onRecordingStatus(status: RecordingStatus) {}
        fun onRecordingCompleted(result: RecordedStepsResult) {}
        fun onMacroStatus(status: MacroExecutionStatus) {}
        fun onSelectionCopied(text: String, normalized: Boolean) {}
        fun onPhoneCandidatesDetected(
            selected: String,
            candidates: List<CopiedPhoneCandidate>,
            source: String,
        ) {}
        fun onMacrosSyncedFromDesktop(count: Int) {}
        fun onSuperButtonsChanged() {}
        fun onVoiceClipsChanged() {}
        fun onVoiceStateChanged() {}
        fun onVoiceResult(ok: Boolean, message: String) {}
        fun onSuperRecoveryChanged(enabled: Boolean?) {}
        fun onSuperCandidates(promptId: String, candidates: List<CopiedPhoneCandidate>) {}
        fun onAutoWrapStateChanged(enabled: Boolean, state: String, dryRun: Boolean) {}
        fun onAutoWrapResult(ok: Boolean, dryRun: Boolean, message: String) {}
        fun onCommandResult(command: String, ok: Boolean, message: String?) {}
        fun onError(code: String, message: String) {}
    }

    data class VoiceState(val route: String = "unknown", val playback: String = "stopped", val recording: Boolean = false, val error: String = "", val microphone: String = "")
    @Volatile var voiceState = VoiceState()
        private set
    data class VoiceClip(val id: String, val name: String)
    @Volatile var voiceClips: List<VoiceClip> = emptyList()
        private set

    data class SuperButton(val id: String, val name: String)
    @Volatile var superButtons: List<SuperButton> = emptyList()
        private set

    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<Listener>()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val writeExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "zoltool-bt-writer").apply { isDaemon = true }
    }
    private val socketLock = Any()
    private val sessionGeneration = AtomicInteger(0)
    private val pendingWriteCount = AtomicInteger(0)

    // Batch only adjacent events of the same type/direction. Command boundaries
    // seal the batch so a later gesture can never leapfrog a click or recording stop.
    private val inputQueueLock = Any()
    private val inputBatches = OrderedInputBatches<OutputStream>()

    private fun enqueueInput(type: String, dx: Int, dy: Int): Boolean {
        if (dx == 0 && dy == 0) return true
        if (!lastStatus.isConnected) return false
        val output = synchronized(socketLock) { activeOutput } ?: return false
        synchronized(inputQueueLock) {
            val (next, isNew) = inputBatches.append(output, type, dx, dy)
            if (!isNew) return true
            writeExecutor.execute {
                val (bx, by) = synchronized(inputQueueLock) {
                    inputBatches.take(next)
                }
                if (synchronized(socketLock) { activeOutput !== output }) return@execute
                try {
                    writeLineBlocking(output, "{\"type\":\"$type\",\"dx\":$bx,\"dy\":$by}")
                } catch (_: Exception) {
                    closeActiveSocket(expectedOutput = output)
                }
            }
        }
        return true
    }

    @Volatile
    private var appContext: Context? = null

    @Volatile
    private var activeSocket: BluetoothSocket? = null

    @Volatile
    private var activeOutput: OutputStream? = null

    @Volatile
    private var connectionJob: Job? = null

    @Volatile
    private var currentAddress: String = ""

    @Volatile
    private var currentPin: String = ""

    @Volatile
    private var currentDeviceLabel: String = ""

    @Volatile
    private var shouldReconnect: Boolean = false

    @Volatile
    private var reconnectAttempt: Int = 0

    @Volatile
    var lastStatus: StatusSnapshot = StatusSnapshot()
        private set

    @Volatile
    var superRecoveryEnabled: Boolean? = null
        private set

    @Volatile
    var lastMacroStatus: MacroExecutionStatus? = null
        private set

    @Volatile
    var lastAutoWrapEnabled: Boolean = false
        private set

    @Volatile
    var lastAutoWrapState: String = "DISABLED"
        private set

    @Volatile
    var lastAutoWrapDryRun: Boolean = false
        private set

    private fun publishAutoWrapState(enabled: Boolean, state: String, dryRun: Boolean) {
        val changed = lastAutoWrapEnabled != enabled || lastAutoWrapState != state || lastAutoWrapDryRun != dryRun
        lastAutoWrapEnabled = enabled
        lastAutoWrapState = state
        lastAutoWrapDryRun = dryRun
        if (changed) {
            mainHandler.post { listeners.forEach { it.onAutoWrapStateChanged(enabled, state, dryRun) } }
        }
    }

    private fun resetAutoWrapState() {
        publishAutoWrapState(enabled = false, state = "DISABLED", dryRun = false)
    }

    fun isValidPin(pin: String): Boolean = PIN_REGEX.matches(pin.trim())
    fun isValidMac(mac: String): Boolean = MAC_REGEX.matches(mac.trim())

    fun hasConnectPermission(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        return ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.BLUETOOTH_CONNECT,
        ) == PackageManager.PERMISSION_GRANTED
    }

    fun hasScanPermission(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        return ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.BLUETOOTH_SCAN,
        ) == PackageManager.PERMISSION_GRANTED
    }

    fun getAdapter(context: Context): BluetoothAdapter? {
        val manager = context.applicationContext.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
        return manager?.adapter
    }

    fun isBluetoothSupported(context: Context): Boolean = getAdapter(context) != null
    fun isBluetoothEnabled(context: Context): Boolean = getAdapter(context)?.isEnabled == true

    @SuppressLint("MissingPermission")
    fun getPairedDevices(context: Context): List<PairedDevice> {
        if (!hasConnectPermission(context)) return emptyList()
        val adapter = getAdapter(context) ?: return emptyList()
        return try {
            adapter.bondedDevices.orEmpty()
                .map { device ->
                    PairedDevice(
                        name = device.name?.takeIf { it.isNotBlank() } ?: device.address,
                        address = device.address.uppercase(Locale.US),
                    )
                }
                .sortedBy { it.name.lowercase(Locale.getDefault()) }
        } catch (_: SecurityException) {
            emptyList()
        }
    }

    fun addListener(listener: Listener) {
        listeners.add(listener)
    }

    fun removeListener(listener: Listener) {
        listeners.remove(listener)
    }

    fun connectWithSavedSettings(context: Context): Boolean {
        val mac = ZolToolPrefs.getBluetoothAddress(context)
        val pin = ZolToolPrefs.getPin(context)
        if (!isValidMac(mac) || !isValidPin(pin) || !hasConnectPermission(context) || !isBluetoothEnabled(context)) {
            return false
        }
        return connect(context, mac, pin)
    }

    fun connect(context: Context, address: String, pin: String): Boolean {
        val ctx = context.applicationContext
        appContext = ctx
        val cleanMac = address.trim().uppercase(Locale.US)
        val cleanPin = pin.trim()

        if (!isBluetoothSupported(ctx)) {
            emitErrorState("BT_UNSUPPORTED")
            return false
        }
        if (!hasConnectPermission(ctx)) {
            emitErrorState("BT_PERMISSION_REQUIRED")
            return false
        }
        if (!isBluetoothEnabled(ctx)) {
            emitErrorState("BT_DISABLED")
            return false
        }
        if (!isValidMac(cleanMac)) {
            emitErrorState("INVALID_BT_DEVICE")
            return false
        }
        if (!isValidPin(cleanPin)) {
            updateStatus(
                StatusSnapshot(
                    state = ConnectionState.AUTH_ERROR,
                    errorMessage = "INVALID_PIN",
                ),
            )
            return false
        }

        disconnectInternal(keepIntent = true)
        currentAddress = cleanMac
        currentPin = cleanPin
        currentDeviceLabel = ZolToolPrefs.getBluetoothName(ctx).ifBlank { cleanMac }
        reconnectAttempt = 0
        startConnectionLoop()
        return true
    }

    fun disconnect() {
        disconnectInternal(keepIntent = false)
    }

    fun activeSyncedDeviceId(): String? {
        val status = lastStatus
        if (!status.isConnected) return null
        val deviceId = status.desktopDeviceId ?: return null
        return if (MacroStorage.canMutateSession(deviceId)) deviceId else null
    }

    private fun clearSessionMacros() {
        MacroStorage.clearSession(appContext)
        superButtons = emptyList()
        voiceClips = emptyList()
        voiceState = VoiceState()
        mainHandler.post { listeners.forEach { it.onSuperButtonsChanged(); it.onVoiceClipsChanged(); it.onVoiceStateChanged() } }
    }

    private fun disconnectInternal(keepIntent: Boolean) {
        sessionGeneration.incrementAndGet()
        shouldReconnect = keepIntent
        connectionJob?.cancel()
        connectionJob = null
        closeActiveSocket()
        clearSessionMacros()
        resetAutoWrapState()
        if (!keepIntent) {
            lastMacroStatus = null
            updateStatus(StatusSnapshot())
        }
    }

    private fun closeActiveSocket(expectedOutput: OutputStream? = null) {
        val toClose = synchronized(socketLock) {
            if (expectedOutput != null && activeOutput !== expectedOutput) {
                return@synchronized null
            }
            val prev = activeSocket
            activeSocket = null
            activeOutput = null
            prev
        }
        try {
            toClose?.close()
        } catch (_: Exception) {
            // Ignore close failure.
        }
    }

    private fun emitErrorState(code: String) {
        updateStatus(
            StatusSnapshot(
                state = ConnectionState.ERROR,
                errorMessage = code,
                peerLabel = currentDeviceLabel.ifBlank { currentAddress.ifBlank { null } },
            ),
        )
    }

    private fun nextBackoffMs(attempt: Int): Long {
        val base = min(1000.0 * 1.8.pow(attempt.toDouble()), 15_000.0).toLong()
        return base + Random.nextLong(0, 300)
    }

    @SuppressLint("MissingPermission")
    private suspend fun openRfcommSocket(ctx: Context, adapter: BluetoothAdapter, address: String): BluetoothSocket {
        if (hasScanPermission(ctx)) {
            try {
                if (adapter.isDiscovering) adapter.cancelDiscovery()
            } catch (_: SecurityException) {
                // Ignore if discovery cannot be cancelled.
            }
        }
        val device = adapter.getRemoteDevice(address)
        // Prefer encrypted SPP; fall back to insecure RFCOMM if the Windows stack rejects secure SDP.
        val secure = device.createRfcommSocketToServiceRecord(SPP_UUID)
        synchronized(socketLock) { activeSocket = secure }
        return try {
            secure.connect()
            secure
        } catch (primaryErr: IOException) {
            try { secure.close() } catch (_: IOException) {}
            if (!shouldReconnect) throw primaryErr
            // Give the Windows RFCOMM listener a brief moment to settle after a rejected handshake.
            delay(250L)
            val insecure = device.createInsecureRfcommSocketToServiceRecord(SPP_UUID)
            synchronized(socketLock) { activeSocket = insecure }
            try {
                insecure.connect()
                insecure
            } catch (_: IOException) {
                try { insecure.close() } catch (_: IOException) {}
                // Refresh Android's cached SDP records in case the desktop app updated/restarted
                // and Windows assigned a new RFCOMM channel for the SPP service.
                try {
                    device.fetchUuidsWithSdp()
                } catch (_: Throwable) {
                    // Best-effort cache refresh; ignored if unsupported or blocked.
                }
                throw primaryErr
            }
        }
    }

    private fun startConnectionLoop() {
        val generation = sessionGeneration.incrementAndGet()
        connectionJob?.cancel()
        connectionJob = scope.launch {
            while (isActive && shouldReconnect && sessionGeneration.get() == generation) {
                val ctx = appContext ?: break
                if (!hasConnectPermission(ctx)) {
                    shouldReconnect = false
                    emitErrorState("BT_PERMISSION_REQUIRED")
                    break
                }
                val adapter = getAdapter(ctx)
                if (adapter == null) {
                    shouldReconnect = false
                    emitErrorState("BT_UNSUPPORTED")
                    break
                }
                if (!adapter.isEnabled) {
                    shouldReconnect = false
                    emitErrorState("BT_DISABLED")
                    break
                }

                updateStatus(
                    StatusSnapshot(
                        state = ConnectionState.CONNECTING,
                        peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                    ),
                )

                var pingJob: Job? = null
                try {
                    val btSocket = openRfcommSocket(ctx, adapter, currentAddress)
                    if (!isActive || !shouldReconnect) {
                        btSocket.close()
                        break
                    }

                    val output = btSocket.outputStream
                    synchronized(socketLock) {
                        activeSocket = btSocket
                        activeOutput = output
                    }

                    updateStatus(
                        StatusSnapshot(
                            state = ConnectionState.AUTHENTICATING,
                            peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                        ),
                    )

                    val authPayload = JSONObject().apply {
                        put("type", "AUTH")
                        put("role", "phone")
                        put("pin", currentPin)
                        put("deviceName", "${Build.MANUFACTURER} ${Build.MODEL}".trim())
                        put("version", BuildConfig.VERSION_NAME)
                    }
                    val connectedAtMs = System.currentTimeMillis()
                    val lastInboundAtMs = java.util.concurrent.atomic.AtomicLong(connectedAtMs)
                    val lastPingSentAtMs = java.util.concurrent.atomic.AtomicLong(connectedAtMs)
                    writeLineBlocking(output, authPayload.toString())

                    pingJob = launch {
                        while (isActive && shouldReconnect) {
                            delay(4_000L)
                            val now = System.currentTimeMillis()
                            val state = lastStatus.state
                            if (state == ConnectionState.AUTHENTICATING && (now - connectedAtMs) > AUTH_TIMEOUT_MS) {
                                closeActiveSocket()
                                break
                            }
                            if (state == ConnectionState.CONNECTED) {
                                val lastIn = lastInboundAtMs.get()
                                if ((now - lastIn) > INBOUND_IDLE_TIMEOUT_MS) {
                                    closeActiveSocket()
                                    break
                                }
                                if ((now - lastIn) >= PING_INTERVAL_MS && (now - lastPingSentAtMs.get()) >= PING_INTERVAL_MS) {
                                    lastPingSentAtMs.set(now)
                                    enqueueWrite(JSONObject().put("type", "PING").put("ts", now))
                                }
                            }
                        }
                    }

                    val reader = BufferedReader(InputStreamReader(btSocket.inputStream, Charsets.UTF_8))
                    while (isActive && shouldReconnect) {
                        val line = reader.readLine() ?: break
                        lastInboundAtMs.set(System.currentTimeMillis())
                        val trimmed = line.trim()
                        if (trimmed.isNotEmpty()) {
                            dispatchIncoming(trimmed, generation)
                        }
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (_: SecurityException) {
                    if (sessionGeneration.get() == generation) {
                        shouldReconnect = false
                        emitErrorState("BT_PERMISSION_REQUIRED")
                    }
                    break
                } catch (_: Exception) {
                    if (sessionGeneration.get() == generation && shouldReconnect && lastStatus.state != ConnectionState.AUTH_ERROR) {
                        emitErrorState("BT_CONNECT_FAILED")
                    }
                } finally {
                    pingJob?.cancel()
                    if (sessionGeneration.get() == generation) {
                        closeActiveSocket()
                        clearSessionMacros()
                        resetAutoWrapState()
                    }
                }

                if (sessionGeneration.get() != generation || !shouldReconnect || lastStatus.state == ConnectionState.AUTH_ERROR) {
                    break
                }

                if (lastStatus.state != ConnectionState.ERROR) {
                    emitErrorState("BT_DISCONNECTED")
                }

                val backoff = nextBackoffMs(reconnectAttempt)
                reconnectAttempt += 1
                delay(backoff)
            }

            if (sessionGeneration.get() == generation &&
                !shouldReconnect &&
                lastStatus.state != ConnectionState.AUTH_ERROR &&
                lastStatus.state != ConnectionState.ERROR
            ) {
                clearSessionMacros()
                resetAutoWrapState()
                lastMacroStatus = null
                updateStatus(StatusSnapshot())
            }
        }
    }

    private fun dispatchIncoming(raw: String, generation: Int) {
        if (sessionGeneration.get() != generation) return
        val msg = try {
            JSONObject(raw)
        } catch (_: Exception) {
            return
        }

        when (msg.optString("type").uppercase(Locale.US)) {
            "AUTH_OK" -> {
                reconnectAttempt = 0
                val desktopName = msg.optString("desktopName").ifBlank { currentDeviceLabel.ifBlank { currentAddress } }
                val desktopVersion = msg.optString("version").ifBlank { null }
                val desktopDeviceId = MacroStorage.normalizeDeviceId(
                    msg.optString("deviceId").ifBlank { msg.optString("device_id") },
                ).ifBlank { "mac:${currentAddress.uppercase(Locale.US)}" }
                // Reset to an empty session bound exclusively to this laptop before publishing CONNECTED.
                MacroStorage.beginSession(appContext, desktopDeviceId)
                publishAutoWrapState(
                    enabled = msg.optBoolean("autoWrapEnabled", false),
                    state = msg.optString("autoWrapState", "DISABLED").ifBlank { "DISABLED" },
                    dryRun = msg.optBoolean("autoWrapDryRun", false),
                )
                updateStatus(
                    StatusSnapshot(
                        state = ConnectionState.CONNECTED,
                        desktopName = desktopName,
                        desktopVersion = desktopVersion,
                        desktopDeviceId = desktopDeviceId,
                        peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                    ),
                )
                // The connected laptop is the sole source of truth: pull its macros instead of merging.
                requestMacros()
            }

            "AUTH_ERROR" -> {
                val reason = msg.optString("code", "INVALID_PIN").ifBlank { "INVALID_PIN" }
                shouldReconnect = false
                clearSessionMacros()
                resetAutoWrapState()
                updateStatus(
                    StatusSnapshot(
                        state = ConnectionState.AUTH_ERROR,
                        errorMessage = reason,
                        peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                    ),
                )
                closeActiveSocket()
            }

            "SYNC_MACROS" -> {
                val ctx = appContext ?: return
                val arr = msg.optJSONArray("macros") ?: return
                val incomingDeviceId = msg.optString("deviceId").ifBlank { msg.optString("device_id") }
                val result = MacroStorage.applyAuthoritativeSync(ctx, arr, incomingDeviceId)
                if (result.accepted) {
                    mainHandler.post { listeners.forEach { it.onMacrosSyncedFromDesktop(result.macros.size) } }
                }
            }

            "GET_MACROS" -> {
                // Connected laptop is authoritative; never push phone-side cache back to overwrite it.
            }

            "VOICE_STATE" -> {
                val route = msg.optString("route").takeIf { it in setOf("off", "active", "error") } ?: "unknown"
                val playback = msg.optString("playback").takeIf { it in setOf("playing", "paused", "pausing", "stopping", "stopped") } ?: "stopped"
                voiceState = VoiceState(route, playback, msg.optBoolean("recording"), msg.optString("error").take(200), msg.optString("microphone").take(100))
                mainHandler.post { listeners.forEach { it.onVoiceStateChanged() } }
            }
            "VOICE_CLIPS" -> {
                val arr = msg.optJSONArray("clips") ?: JSONArray()
                val clips = mutableListOf<VoiceClip>()
                for (i in 0 until minOf(arr.length(), 200)) {
                    val item = arr.optJSONObject(i) ?: continue
                    val id = item.optString("id")
                    val name = item.optString("name").take(80)
                    if (id.matches(Regex("[0-9a-f]{32}")) && name.isNotBlank()) clips.add(VoiceClip(id, name))
                }
                voiceClips = clips
                mainHandler.post { listeners.forEach { it.onVoiceClipsChanged() } }
            }
            "VOICE_RESULT" -> {
                val ok = msg.optBoolean("ok", false)
                val error = msg.optString("error").take(200)
                mainHandler.post { listeners.forEach { it.onVoiceResult(ok, error) } }
            }
            "SUPER_BUTTONS" -> {
                val arr = msg.optJSONArray("buttons") ?: JSONArray()
                val buttons = mutableListOf<SuperButton>()
                for (i in 0 until minOf(arr.length(), 200)) {
                    val item = arr.optJSONObject(i) ?: continue
                    val id = item.optString("id").take(128)
                    val name = item.optString("name").take(80)
                    if (id.isNotBlank() && name.isNotBlank()) buttons.add(SuperButton(id, name))
                }
                superButtons = buttons
                mainHandler.post { listeners.forEach { it.onSuperButtonsChanged() } }
            }
            "SUPER_RECOVERY_STATE" -> {
                if (!msg.has("enabled") || msg.opt("enabled") !is Boolean) return
                superRecoveryEnabled = msg.optBoolean("enabled")
                val value = superRecoveryEnabled
                mainHandler.post { listeners.forEach { it.onSuperRecoveryChanged(value) } }
            }
            "SUPER_CANDIDATES" -> {
                val id = msg.optString("promptId")
                val candidates = parseCopiedPhoneCandidates(msg.optJSONArray("candidates"))
                if (id.isNotBlank() && candidates.size >= 2) mainHandler.post {
                    listeners.forEach { it.onSuperCandidates(id, candidates) }
                }
            }

            "AUTO_WRAP_STATE" -> {
                publishAutoWrapState(
                    enabled = msg.optBoolean("enabled", false),
                    state = msg.optString("state", "DISABLED").ifBlank { "DISABLED" },
                    dryRun = msg.optBoolean("dryRun", false),
                )
            }

            "AUTO_WRAP_RESULT" -> {
                val ok = msg.optBoolean("ok", false)
                val dryRun = msg.optBoolean("dryRun", false)
                val message = msg.optString("message", "")
                mainHandler.post { listeners.forEach { it.onAutoWrapResult(ok, dryRun, message) } }
            }

            "REMOTE_EDIT_FOCUS" -> {
                val id = msg.optString("requestId", "")
                if (id.isNotBlank()) mainHandler.post { listeners.forEach { it.onRemoteEditFocus(id) } }
            }

            "COORDINATE_PICKED" -> {
                val coord = PickedCoordinate(
                    x = msg.optInt("x", 0),
                    y = msg.optInt("y", 0),
                    requestId = msg.optString("requestId").ifBlank { null },
                    stepIndex = msg.optInt("stepIndex", 0),
                )
                mainHandler.post { listeners.forEach { it.onCoordinatePicked(coord) } }
            }

            "PICKER_CANCELLED" -> {
                val reason = msg.optString("reason", "CANCELLED")
                mainHandler.post { listeners.forEach { it.onPickerCancelled(reason) } }
            }

            "RECORDING_STATUS" -> {
                val status = RecordingStatus(
                    requestId = msg.optString("requestId").ifBlank { null },
                    state = msg.optString("state", "cancelled"),
                    stepCount = msg.optInt("stepCount", 0),
                    mode = msg.optString("mode", "live"),
                    message = msg.optString("message", ""),
                )
                mainHandler.post { listeners.forEach { it.onRecordingStatus(status) } }
            }

            "RECORDING_COMPLETED" -> {
                val arr = msg.optJSONArray("steps") ?: JSONArray()
                val parsed = mutableListOf<MacroStep>()
                for (i in 0 until arr.length()) {
                    val obj = arr.optJSONObject(i) ?: continue
                    parsed.add(MacroStep.fromJson(obj))
                }
                val result = RecordedStepsResult(
                    requestId = msg.optString("requestId").ifBlank { null },
                    mode = msg.optString("mode", "live"),
                    steps = parsed,
                )
                mainHandler.post { listeners.forEach { it.onRecordingCompleted(result) } }
            }

            "MACRO_STATUS" -> {
                val status = MacroExecutionStatus(
                    macroId = msg.optString("macroId", ""),
                    name = msg.optString("name", "Macro"),
                    status = msg.optString("status", ""),
                    stepIndex = msg.optInt("stepIndex", 0),
                    totalSteps = msg.optInt("totalSteps", 0),
                    nextDelayMs = msg.optLong("nextDelayMs", 0L),
                    message = msg.optString("message", ""),
                )
                lastMacroStatus = if (status.isRunning) status else null
                mainHandler.post { listeners.forEach { it.onMacroStatus(status) } }
            }

            "MACRO_DONE" -> {
                val alreadyDone = lastMacroStatus == null
                lastMacroStatus = null
                if (!alreadyDone) {
                    val status = MacroExecutionStatus(
                        macroId = msg.optString("macroId", ""),
                        name = msg.optString("name", "Macro"),
                        status = "completed",
                        stepIndex = msg.optInt("totalSteps", 1),
                        totalSteps = msg.optInt("totalSteps", 1),
                    )
                    mainHandler.post { listeners.forEach { it.onMacroStatus(status) } }
                }
            }

            "COPY_SUCCESS", "PHONE_COPIED" -> {
                // Prefer full copied text over extracted phone so non-phone sentences containing digits are preserved.
                val text = msg.optString("text").ifBlank { msg.optString("phone") }
                val normalized = msg.optBoolean("normalized", false)
                val source = msg.optString("source", "")
                val candidates = parseCopiedPhoneCandidates(msg.optJSONArray("candidates"))
                if (text.isNotBlank()) {
                    mainHandler.post {
                        listeners.forEach { listener ->
                            listener.onSelectionCopied(text, normalized)
                            listener.onPhoneCandidatesDetected(text, candidates, source)
                        }
                    }
                }
            }

            "COMMAND_RESULT" -> {
                val command = msg.optString("command", "")
                val ok = msg.optBoolean("ok", false)
                val detail = if (ok) {
                    msg.optString("message").ifBlank { null }
                } else {
                    msg.optString("error", "Command failed")
                }
                mainHandler.post { listeners.forEach { it.onCommandResult(command, ok, detail) } }
            }

            "ERROR" -> {
                val code = msg.optString("code", "ERROR")
                val message = msg.optString("message", code)
                mainHandler.post { listeners.forEach { it.onError(code, message) } }
            }
        }
    }

    private fun newRequestId(): String = UUID.randomUUID().toString().substring(0, 8)

    private fun writeLineBlocking(output: OutputStream, jsonLine: String) {
        // Synchronize on the per-socket OutputStream instead of socketLock so a stalled RFCOMM
        // write can never block closeActiveSocket(), disconnect(), or UI-thread enqueueWrite().
        val bytes = "$jsonLine\n".toByteArray(Charsets.UTF_8)
        synchronized(output) {
            output.write(bytes)
            output.flush()
        }
    }

    private fun enqueueWrite(payload: JSONObject): Boolean {
        val output = synchronized(socketLock) { activeOutput } ?: return false
        if (pendingWriteCount.incrementAndGet() > 128) {
            pendingWriteCount.decrementAndGet()
            return false
        }
        val encoded = payload.toString()
        synchronized(inputQueueLock) {
            inputBatches.seal()
            writeExecutor.execute {
                try {
                    if (synchronized(socketLock) { activeOutput !== output }) {
                        return@execute
                    }
                    writeLineBlocking(output, encoded)
                } catch (_: Exception) {
                    closeActiveSocket(expectedOutput = output)
                } finally {
                    pendingWriteCount.decrementAndGet()
                }
            }
        }
        return true
    }

    private fun send(payload: JSONObject): Boolean {
        if (!lastStatus.isConnected) return false
        return enqueueWrite(payload)
    }

    private fun updateStatus(snapshot: StatusSnapshot) {
        if (!snapshot.isConnected) superRecoveryEnabled = null
        lastStatus = snapshot
        mainHandler.post { listeners.forEach { it.onStatusChanged(snapshot) } }
    }

    private fun parseCopiedPhoneCandidates(arr: JSONArray?): List<CopiedPhoneCandidate> {
        if (arr == null || arr.length() == 0) return emptyList()
        val out = ArrayList<CopiedPhoneCandidate>(arr.length().coerceAtMost(4))
        val seen = HashSet<String>()
        for (i in 0 until arr.length()) {
            val obj = arr.optJSONObject(i) ?: continue
            val phone = obj.optString("phone").trim()
            if (phone.isEmpty() || !seen.add(phone)) continue
            val raw = obj.optString("raw").ifBlank { phone }
            val bboxArr = obj.optJSONArray("bbox")
            val bbox = if (bboxArr != null && bboxArr.length() == 4) {
                listOf(
                    bboxArr.optInt(0),
                    bboxArr.optInt(1),
                    bboxArr.optInt(2),
                    bboxArr.optInt(3),
                )
            } else {
                null
            }
            out.add(CopiedPhoneCandidate(phone = phone, raw = raw, bbox = bbox))
            if (out.size >= 4) break
        }
        return out
    }

    fun sendCopySelection(autoDetect: Boolean = true): Boolean = send(
        JSONObject()
            .put("type", "COPY_SELECTION")
            .put("requestId", newRequestId())
            .put("autoDetect", autoDetect),
    )

    fun sendSelectCopiedPhone(candidate: CopiedPhoneCandidate): Boolean = send(
        JSONObject().apply {
            put("type", "SELECT_COPIED_PHONE")
            put("requestId", newRequestId())
            put("phone", candidate.phone)
            put("raw", candidate.raw)
            candidate.bbox?.takeIf { it.size == 4 }?.let { box ->
                put("bbox", JSONArray(box))
            }
        },
    )

    fun sendPasteText(text: String? = null): Boolean = send(
        JSONObject().apply {
            put("type", "PASTE_TEXT")
            put("requestId", newRequestId())
            if (!text.isNullOrEmpty()) {
                put("text", text)
            } else {
                put("normalizePhone", true)
            }
        },
    )

    fun sendLiveTextEdit(backspaces: Int, text: String): Boolean = send(
        JSONObject().put("type", "LIVE_TEXT_EDIT").put("backspaces", backspaces).put("text", text),
    )

    fun sendTypeText(text: String): Boolean = send(
        JSONObject().put("type", "TYPE_TEXT").put("requestId", newRequestId()).put("text", text),
    )

    fun sendSetAutoWrap(enabled: Boolean): Boolean = send(
        JSONObject()
            .put("type", "SET_AUTO_WRAP")
            .put("requestId", newRequestId())
            .put("enabled", enabled),
    )

    fun sendRunWrapUp(mode: String = "silent"): Boolean = send(
        JSONObject()
            .put("type", "RUN_WRAP_UP")
            .put("requestId", newRequestId())
            .put("mode", mode),
    )

    fun sendHotkey(keys: List<String>): Boolean = send(
        JSONObject().apply {
            put("type", "HOTKEY")
            put("requestId", newRequestId())
            val arr = JSONArray()
            keys.forEach { arr.put(it) }
            put("keys", arr)
        },
    )

    fun sendMouseMove(dx: Int, dy: Int): Boolean = enqueueInput("MOUSE_MOVE", dx, dy)

    fun sendMouseClickWithFocusProbe(requestId: String): Boolean = send(
        JSONObject().put("type", "MOUSE_CLICK").put("button", "left")
            .put("requestId", requestId).put("probeEditable", true),
    )

    fun sendMouseClick(button: String = "left", doubleClick: Boolean = false): Boolean = send(
        JSONObject().put("type", "MOUSE_CLICK").put("button", button).put("doubleClick", doubleClick),
    )

    fun sendScroll(dx: Int, dy: Int): Boolean = enqueueInput("SCROLL", dx, dy)

    fun sendRunMacro(macro: CustomMacro): Boolean = send(
        JSONObject().apply {
            put("type", "RUN_MACRO")
            put("requestId", newRequestId())
            put("macroId", macro.id)
            put("name", macro.name)
            put("macro", macro.toJson())
        },
    )

    fun sendStopMacro(): Boolean = send(JSONObject().put("type", "STOP_MACRO"))

    fun sendSetSuperRecovery(enabled: Boolean): Boolean = send(
        JSONObject().put("type", "SET_SUPER_RECOVERY").put("enabled", enabled),
    )
    fun requestVoiceClips(): Boolean = send(JSONObject().put("type", "VOICE_LIST"))
    fun sendVoiceCommand(action: String, id: String = ""): Boolean =
        send(JSONObject().put("type", "VOICE_COMMAND").put("action", action).put("id", id))

    fun sendRunSuper(id: String): Boolean = send(JSONObject().put("type", "RUN_SUPER").put("id", id))
    fun sendSuperChoice(id: String, index: Int): Boolean = send(
        JSONObject().put("type", "SUPER_CHOICE").put("promptId", id).put("index", index),
    )

    fun sendPickCoordinate(stepIndex: Int): String? {
        val reqId = newRequestId()
        val ok = send(
            JSONObject()
                .put("type", "PICK_COORDINATE")
                .put("requestId", reqId)
                .put("stepIndex", stepIndex),
        )
        return if (ok) reqId else null
    }

    fun sendCancelPickCoordinate(): Boolean = send(JSONObject().put("type", "CANCEL_PICK_COORDINATE"))

    fun sendStartRecording(mode: String = "live"): String? {
        val reqId = newRequestId()
        val ok = send(
            JSONObject()
                .put("type", "START_RECORDING")
                .put("requestId", reqId)
                .put("mode", if (mode == "pick") "pick" else "live"),
        )
        return if (ok) reqId else null
    }

    fun sendStopRecording(requestId: String? = null, cancel: Boolean = false): Boolean = send(
        JSONObject().apply {
            put("type", "STOP_RECORDING")
            if (!requestId.isNullOrBlank()) put("requestId", requestId)
            put("cancel", cancel)
        },
    )

    fun requestMacros(): Boolean {
        val deviceId = lastStatus.desktopDeviceId
        return send(
            JSONObject().apply {
                put("type", "GET_MACROS")
                if (!deviceId.isNullOrBlank()) put("deviceId", deviceId)
            },
        )
    }

    fun sendSyncMacros(macros: List<CustomMacro>, mode: String = "replace"): Boolean {
        val deviceId = activeSyncedDeviceId() ?: return false
        return send(
            JSONObject().apply {
                put("type", "SYNC_MACROS")
                // Only explicit laptop-scoped replace updates from active-session user edits are sent.
                put("mode", "replace")
                put("deviceId", deviceId)
                put("macros", MacroStorage.toJsonArray(macros))
                put("updatedAt", System.currentTimeMillis())
            },
        )
    }
}
