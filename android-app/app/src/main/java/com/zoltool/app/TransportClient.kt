package com.zoltool.app

import android.content.Context
import android.os.Build
import android.os.Handler
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet
import kotlin.math.min
import kotlin.math.pow
import kotlin.random.Random

/**
 * Unified transport contract implemented by both Wi-Fi WebSocket ([BridgeClient])
 * and Bluetooth Classic SPP/RFCOMM ([BluetoothBridgeClient]).
 */
interface TransportClient {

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
        val extensionCount: Int = 0,
        val phoneCount: Int = 0,
        val errorMessage: String? = null,
        val mode: ConnectionMode = ConnectionMode.WIFI,
        val peerLabel: String? = null,
    ) {
        val isActive: Boolean
            get() = state == ConnectionState.CONNECTED ||
                state == ConnectionState.CONNECTING ||
                state == ConnectionState.AUTHENTICATING

        val isPairedWithExtension: Boolean
            get() = state == ConnectionState.CONNECTED && extensionCount > 0
    }

    interface Listener {
        fun onStatusChanged(snapshot: StatusSnapshot) {}
        fun onCoordinatePicked(coordinate: PickedCoordinate) {}
        fun onPickerCancelled(reason: String) {}
        fun onMacroStatus(status: MacroExecutionStatus) {}
        fun onPhoneCopied(phone: String) {}
        fun onCommandResult(command: String, ok: Boolean, message: String?) {}
        fun onError(code: String, message: String) {}
    }

    val mode: ConnectionMode
    val lastStatus: StatusSnapshot
    val lastMacroStatus: MacroExecutionStatus?

    fun addListener(listener: Listener)
    fun removeListener(listener: Listener)

    /**
     * Connects to the bridge server using [target] (WebSocket URL for Wi-Fi,
     * paired laptop Bluetooth MAC address for Bluetooth) and a 4–6 digit [pin].
     */
    fun connect(context: Context, target: String, pin: String): Boolean
    fun disconnect()

    fun sendCopyPhone(): Boolean
    fun sendOpenDetails(phone: String? = null): Boolean
    fun sendBackToCall(): Boolean
    fun sendMouseMove(dx: Int, dy: Int): Boolean
    fun sendMouseClick(button: String = "left", doubleClick: Boolean = false): Boolean
    fun sendScroll(dx: Int, dy: Int): Boolean
    fun sendRunMacro(macro: CustomMacro): Boolean
    fun sendStopMacro(): Boolean
    fun sendPickCoordinate(stepIndex: Int): String?
    fun sendCancelPickCoordinate(): Boolean
    fun sendSyncMacros(macros: List<CustomMacro>): Boolean
}

/**
 * Shared validation, JSON message builders, backoff timing, and incoming frame dispatch
 * reused by both WebSocket and Bluetooth SPP transports.
 */
object TransportProtocol {
    val PIN_REGEX = Regex("^\\d{4,6}$")
    val URL_REGEX = Regex("^wss?://.+", RegexOption.IGNORE_CASE)
    val MAC_REGEX = Regex("^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")

    fun isValidPin(pin: String): Boolean = PIN_REGEX.matches(pin.trim())
    fun isValidUrl(url: String): Boolean = URL_REGEX.matches(url.trim())
    fun isValidMac(mac: String): Boolean = MAC_REGEX.matches(mac.trim())

    fun nextBackoffMs(attempt: Int): Long {
        val base = min(1000.0 * 1.8.pow(attempt.toDouble()), 30_000.0).toLong()
        return base + Random.nextLong(0, 300)
    }

    fun newRequestId(): String = UUID.randomUUID().toString().substring(0, 8)

    fun buildAuth(pin: String): JSONObject = JSONObject().apply {
        put("type", "AUTH")
        put("role", "phone")
        put("pin", pin.trim())
        put("deviceName", "${Build.MANUFACTURER} ${Build.MODEL}".trim())
        put("version", BuildConfig.VERSION_NAME)
    }

    fun buildPing(): JSONObject = JSONObject().apply {
        put("type", "PING")
        put("ts", System.currentTimeMillis())
    }

    fun buildCopyPhone(): JSONObject = JSONObject()
        .put("type", "COPY_PHONE")
        .put("requestId", newRequestId())

    fun buildOpenDetails(phone: String?): JSONObject = JSONObject().apply {
        put("type", "OPEN_DETAILS")
        put("requestId", newRequestId())
        if (!phone.isNullOrBlank()) put("phone", phone)
    }

    fun buildBackToCall(): JSONObject = JSONObject()
        .put("type", "BACK_TO_CALL")
        .put("requestId", newRequestId())

    fun buildMouseMove(dx: Int, dy: Int): JSONObject = JSONObject()
        .put("type", "MOUSE_MOVE")
        .put("dx", dx)
        .put("dy", dy)

    fun buildMouseClick(button: String, doubleClick: Boolean): JSONObject = JSONObject()
        .put("type", "MOUSE_CLICK")
        .put("button", button)
        .put("doubleClick", doubleClick)

    fun buildScroll(dx: Int, dy: Int): JSONObject = JSONObject()
        .put("type", "SCROLL")
        .put("dx", dx)
        .put("dy", dy)

    fun buildRunMacro(macro: CustomMacro): JSONObject = JSONObject().apply {
        put("type", "RUN_MACRO")
        put("requestId", newRequestId())
        put("macroId", macro.id)
        put("name", macro.name)
        put("macro", macro.toJson())
    }

    fun buildStopMacro(): JSONObject = JSONObject().put("type", "STOP_MACRO")

    fun buildPickCoordinate(stepIndex: Int, requestId: String): JSONObject = JSONObject()
        .put("type", "PICK_COORDINATE")
        .put("requestId", requestId)
        .put("stepIndex", stepIndex)

    fun buildCancelPickCoordinate(): JSONObject = JSONObject().put("type", "CANCEL_PICK_COORDINATE")

    fun buildSyncMacros(macros: List<CustomMacro>): JSONObject = JSONObject().apply {
        put("type", "SYNC_MACROS")
        put("macros", MacroStorage.toJsonArray(macros))
        put("updatedAt", System.currentTimeMillis())
    }

    interface IncomingCallbacks {
        fun onAuthOk(extensionCount: Int, phoneCount: Int)
        fun onAuthError(message: String)
        fun onPeerStatus(extensionCount: Int, phoneCount: Int)
        fun onGetMacros()
        fun onMacroStatusUpdated(status: MacroExecutionStatus)
    }

    fun dispatchIncoming(
        raw: String,
        mainHandler: Handler,
        listeners: CopyOnWriteArraySet<TransportClient.Listener>,
        callbacks: IncomingCallbacks,
    ) {
        val msg = try {
            JSONObject(raw)
        } catch (_: Exception) {
            return
        }

        when (msg.optString("type")) {
            "AUTH_OK" -> {
                val peers = msg.optJSONObject("peers")
                callbacks.onAuthOk(
                    extensionCount = peers?.optInt("extensions", 0) ?: 0,
                    phoneCount = peers?.optInt("phones", 1) ?: 1,
                )
            }

            "AUTH_ERROR" -> {
                val reason = msg.optString("message", msg.optString("code", "INVALID_PIN"))
                callbacks.onAuthError(reason)
            }

            "PEER_STATUS" -> {
                callbacks.onPeerStatus(
                    extensionCount = msg.optInt("extensions", 0),
                    phoneCount = msg.optInt("phones", 1),
                )
            }

            "GET_MACROS" -> callbacks.onGetMacros()

            "COORDINATE_PICKED" -> {
                val coord = PickedCoordinate(
                    x = msg.optInt("x", 0),
                    y = msg.optInt("y", 0),
                    selector = msg.optString("selector", ""),
                    tagName = msg.optString("tagName", ""),
                    textPreview = msg.optString("textPreview", ""),
                    requestId = msg.optString("requestId").ifBlank { null },
                    stepIndex = msg.optInt("stepIndex", 0),
                )
                mainHandler.post { listeners.forEach { it.onCoordinatePicked(coord) } }
            }

            "PICKER_CANCELLED" -> {
                val reason = msg.optString("reason", "CANCELLED")
                mainHandler.post { listeners.forEach { it.onPickerCancelled(reason) } }
            }

            "MACRO_STATUS" -> {
                val status = MacroExecutionStatus(
                    macroId = msg.optString("macroId", ""),
                    name = msg.optString("name", "Macro"),
                    status = msg.optString("status", ""),
                    stepIndex = msg.optInt("stepIndex", 0),
                    totalSteps = msg.optInt("totalSteps", 0),
                    message = msg.optString("message", ""),
                )
                callbacks.onMacroStatusUpdated(status)
                mainHandler.post { listeners.forEach { it.onMacroStatus(status) } }
            }

            "MACRO_DONE" -> {
                val status = MacroExecutionStatus(
                    macroId = msg.optString("macroId", ""),
                    name = msg.optString("name", "Macro"),
                    status = "completed",
                    stepIndex = msg.optInt("totalSteps", 1),
                    totalSteps = msg.optInt("totalSteps", 1),
                    message = "Completed",
                )
                callbacks.onMacroStatusUpdated(status)
                mainHandler.post { listeners.forEach { it.onMacroStatus(status) } }
            }

            "PHONE_COPIED", "COPY_SUCCESS" -> {
                val phone = msg.optString("phone", "")
                if (phone.isNotBlank()) {
                    mainHandler.post { listeners.forEach { it.onPhoneCopied(phone) } }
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
}

/**
 * Facade routing all UI/service actions and listeners to whichever [TransportClient]
 * (Wi-Fi WebSocket or Bluetooth SPP) is currently active.
 */
object ActiveTransport : TransportClient {
    private val listeners = CopyOnWriteArraySet<TransportClient.Listener>()
    private val lock = Any()

    @Volatile
    private var currentMode: ConnectionMode = ConnectionMode.WIFI

    @Volatile
    private var initialized: Boolean = false

    private val delegate: TransportClient
        get() = when (currentMode) {
            ConnectionMode.WIFI -> BridgeClient
            ConnectionMode.BLUETOOTH -> BluetoothBridgeClient
        }

    fun ensureInitialized(context: Context) {
        if (initialized) return
        synchronized(lock) {
            if (initialized) return
            val saved = ZolToolPrefs.getConnectionMode(context)
            currentMode = saved
            listeners.forEach {
                BridgeClient.removeListener(it)
                BluetoothBridgeClient.removeListener(it)
                delegate.addListener(it)
            }
            initialized = true
        }
    }

    fun setMode(context: Context, newMode: ConnectionMode, disconnectPrevious: Boolean = true) {
        synchronized(lock) {
            initialized = true
            ZolToolPrefs.setConnectionMode(context, newMode)
            if (currentMode == newMode) return
            val previous = delegate
            if (disconnectPrevious) {
                previous.disconnect()
            }
            listeners.forEach { previous.removeListener(it) }
            currentMode = newMode
            val next = delegate
            listeners.forEach { next.addListener(it) }
        }
    }

    fun connectWithSavedSettings(context: Context): Boolean {
        ensureInitialized(context)
        val pin = ZolToolPrefs.getPin(context)
        if (!TransportProtocol.isValidPin(pin)) return false
        return when (currentMode) {
            ConnectionMode.WIFI -> {
                val url = ZolToolPrefs.getBridgeUrl(context)
                if (TransportProtocol.isValidUrl(url)) BridgeClient.connect(context, url, pin) else false
            }
            ConnectionMode.BLUETOOTH -> {
                val mac = ZolToolPrefs.getBluetoothAddress(context)
                if (TransportProtocol.isValidMac(mac) && BluetoothBridgeClient.hasConnectPermission(context)) {
                    BluetoothBridgeClient.connect(context, mac, pin)
                } else {
                    false
                }
            }
        }
    }

    override val mode: ConnectionMode get() = currentMode
    override val lastStatus: TransportClient.StatusSnapshot get() = delegate.lastStatus
    override val lastMacroStatus: MacroExecutionStatus? get() = delegate.lastMacroStatus

    override fun addListener(listener: TransportClient.Listener) {
        synchronized(lock) {
            listeners.add(listener)
            delegate.addListener(listener)
        }
    }

    override fun removeListener(listener: TransportClient.Listener) {
        synchronized(lock) {
            listeners.remove(listener)
            BridgeClient.removeListener(listener)
            BluetoothBridgeClient.removeListener(listener)
        }
    }

    override fun connect(context: Context, target: String, pin: String): Boolean {
        ensureInitialized(context)
        return delegate.connect(context, target, pin)
    }

    override fun disconnect() {
        BridgeClient.disconnect()
        BluetoothBridgeClient.disconnect()
    }

    override fun sendCopyPhone(): Boolean = delegate.sendCopyPhone()
    override fun sendOpenDetails(phone: String?): Boolean = delegate.sendOpenDetails(phone)
    override fun sendBackToCall(): Boolean = delegate.sendBackToCall()
    override fun sendMouseMove(dx: Int, dy: Int): Boolean = delegate.sendMouseMove(dx, dy)
    override fun sendMouseClick(button: String, doubleClick: Boolean): Boolean = delegate.sendMouseClick(button, doubleClick)
    override fun sendScroll(dx: Int, dy: Int): Boolean = delegate.sendScroll(dx, dy)
    override fun sendRunMacro(macro: CustomMacro): Boolean = delegate.sendRunMacro(macro)
    override fun sendStopMacro(): Boolean = delegate.sendStopMacro()
    override fun sendPickCoordinate(stepIndex: Int): String? = delegate.sendPickCoordinate(stepIndex)
    override fun sendCancelPickCoordinate(): Boolean = delegate.sendCancelPickCoordinate()
    override fun sendSyncMacros(macros: List<CustomMacro>): Boolean = delegate.sendSyncMacros(macros)
}
