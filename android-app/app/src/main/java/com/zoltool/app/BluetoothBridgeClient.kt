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
import org.json.JSONObject
import java.io.BufferedReader
import java.io.IOException
import java.io.InputStreamReader
import java.io.OutputStream
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors

/**
 * Bluetooth Classic SPP (Serial Port Profile / RFCOMM) transport client.
 * Connects to a paired laptop running `bridge-server` on the standard SPP UUID,
 * framing JSON messages with trailing `\n` and performing the exact same PIN
 * authentication handshake and exponential-backoff reconnect as [BridgeClient].
 */
object BluetoothBridgeClient : TransportClient {
    val SPP_UUID: UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
    private const val PING_INTERVAL_MS = 15_000L

    data class PairedDevice(
        val name: String,
        val address: String,
    )

    override val mode: ConnectionMode = ConnectionMode.BLUETOOTH

    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<TransportClient.Listener>()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val writeExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "zoltool-bt-writer").apply { isDaemon = true }
    }
    private val socketLock = Any()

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
    override var lastStatus: TransportClient.StatusSnapshot =
        TransportClient.StatusSnapshot(mode = ConnectionMode.BLUETOOTH)
        private set

    @Volatile
    override var lastMacroStatus: MacroExecutionStatus? = null
        private set

    fun hasConnectPermission(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        return ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.BLUETOOTH_CONNECT,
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

    private val incomingCallbacks = object : TransportProtocol.IncomingCallbacks {
        override fun onAuthOk(extensionCount: Int, phoneCount: Int) {
            reconnectAttempt = 0
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.CONNECTED,
                    extensionCount = extensionCount,
                    phoneCount = phoneCount,
                    mode = ConnectionMode.BLUETOOTH,
                    peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                ),
            )
            appContext?.let { ctx ->
                sendSyncMacros(MacroStorage.loadMacros(ctx))
            }
        }

        override fun onAuthError(message: String) {
            shouldReconnect = false
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.AUTH_ERROR,
                    errorMessage = message,
                    mode = ConnectionMode.BLUETOOTH,
                    peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                ),
            )
            closeActiveSocket()
        }

        override fun onPeerStatus(extensionCount: Int, phoneCount: Int) {
            val cur = lastStatus
            if (cur.state == TransportClient.ConnectionState.CONNECTED) {
                updateStatus(cur.copy(extensionCount = extensionCount, phoneCount = phoneCount))
            }
        }

        override fun onGetMacros() {
            appContext?.let { ctx ->
                sendSyncMacros(MacroStorage.loadMacros(ctx))
            }
        }

        override fun onMacroStatusUpdated(status: MacroExecutionStatus) {
            lastMacroStatus = if (status.isRunning) status else null
        }
    }

    override fun addListener(listener: TransportClient.Listener) {
        listeners.add(listener)
    }

    override fun removeListener(listener: TransportClient.Listener) {
        listeners.remove(listener)
    }

    override fun connect(context: Context, target: String, pin: String): Boolean {
        val ctx = context.applicationContext
        appContext = ctx
        val cleanMac = target.trim().uppercase(Locale.US)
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
        if (!TransportProtocol.isValidMac(cleanMac)) {
            emitErrorState("INVALID_BT_DEVICE")
            return false
        }
        if (!TransportProtocol.isValidPin(cleanPin)) {
            updateStatus(
                TransportClient.StatusSnapshot(
                    state = TransportClient.ConnectionState.AUTH_ERROR,
                    errorMessage = "INVALID_PIN",
                    mode = ConnectionMode.BLUETOOTH,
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

    override fun disconnect() {
        disconnectInternal(keepIntent = false)
    }

    private fun disconnectInternal(keepIntent: Boolean) {
        shouldReconnect = keepIntent
        connectionJob?.cancel()
        connectionJob = null
        closeActiveSocket()
        if (!keepIntent) {
            lastMacroStatus = null
            updateStatus(TransportClient.StatusSnapshot(mode = ConnectionMode.BLUETOOTH))
        }
    }

    private fun closeActiveSocket() {
        val toClose = synchronized(socketLock) {
            val prev = activeSocket
            activeSocket = null
            activeOutput = null
            prev
        }
        try {
            toClose?.close()
        } catch (_: IOException) {
            // Ignore close failure.
        }
    }

    private fun emitErrorState(code: String) {
        updateStatus(
            TransportClient.StatusSnapshot(
                state = TransportClient.ConnectionState.ERROR,
                errorMessage = code,
                mode = ConnectionMode.BLUETOOTH,
                peerLabel = currentDeviceLabel.ifBlank { currentAddress.ifBlank { null } },
            ),
        )
    }

    @SuppressLint("MissingPermission")
    private fun openRfcommSocket(adapter: BluetoothAdapter, address: String): BluetoothSocket {
        val device = adapter.getRemoteDevice(address)
        // Store the candidate socket in activeSocket before calling connect() so disconnect()
        // can abort an in-flight RFCOMM connection immediately. Prefer encrypted SPP, falling
        // back to insecure SPP if the desktop Bluetooth stack rejects secure handshake.
        val secure = device.createRfcommSocketToServiceRecord(SPP_UUID)
        synchronized(socketLock) { activeSocket = secure }
        return try {
            secure.connect()
            secure
        } catch (primaryErr: IOException) {
            try { secure.close() } catch (_: IOException) {}
            if (!shouldReconnect) throw primaryErr
            val insecure = device.createInsecureRfcommSocketToServiceRecord(SPP_UUID)
            synchronized(socketLock) { activeSocket = insecure }
            try {
                insecure.connect()
                insecure
            } catch (_: IOException) {
                try { insecure.close() } catch (_: IOException) {}
                throw primaryErr
            }
        }
    }

    private fun startConnectionLoop() {
        connectionJob?.cancel()
        connectionJob = scope.launch {
            while (isActive && shouldReconnect) {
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
                    TransportClient.StatusSnapshot(
                        state = TransportClient.ConnectionState.CONNECTING,
                        mode = ConnectionMode.BLUETOOTH,
                        peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                    ),
                )

                var pingJob: Job? = null
                try {
                    val btSocket = openRfcommSocket(adapter, currentAddress)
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
                        TransportClient.StatusSnapshot(
                            state = TransportClient.ConnectionState.AUTHENTICATING,
                            mode = ConnectionMode.BLUETOOTH,
                            peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                        ),
                    )

                    writeLineBlocking(output, TransportProtocol.buildAuth(currentPin).toString())

                    pingJob = launch {
                        while (isActive && shouldReconnect) {
                            delay(PING_INTERVAL_MS)
                            if (lastStatus.state == TransportClient.ConnectionState.CONNECTED) {
                                enqueueWrite(TransportProtocol.buildPing())
                            }
                        }
                    }

                    val reader = BufferedReader(InputStreamReader(btSocket.inputStream, Charsets.UTF_8))
                    while (isActive && shouldReconnect) {
                        val line = reader.readLine() ?: break
                        val trimmed = line.trim()
                        if (trimmed.isNotEmpty()) {
                            TransportProtocol.dispatchIncoming(trimmed, mainHandler, listeners, incomingCallbacks)
                        }
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (_: SecurityException) {
                    shouldReconnect = false
                    emitErrorState("BT_PERMISSION_REQUIRED")
                    break
                } catch (e: Exception) {
                    if (shouldReconnect && lastStatus.state != TransportClient.ConnectionState.AUTH_ERROR) {
                        updateStatus(
                            TransportClient.StatusSnapshot(
                                state = TransportClient.ConnectionState.ERROR,
                                errorMessage = e.message ?: "BT_CONNECT_FAILED",
                                mode = ConnectionMode.BLUETOOTH,
                                peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                            ),
                        )
                    }
                } finally {
                    pingJob?.cancel()
                    closeActiveSocket()
                }

                if (!shouldReconnect || lastStatus.state == TransportClient.ConnectionState.AUTH_ERROR) {
                    break
                }

                if (lastStatus.state != TransportClient.ConnectionState.ERROR) {
                    updateStatus(
                        TransportClient.StatusSnapshot(
                            state = TransportClient.ConnectionState.ERROR,
                            errorMessage = "BT_DISCONNECTED",
                            mode = ConnectionMode.BLUETOOTH,
                            peerLabel = currentDeviceLabel.ifBlank { currentAddress },
                        ),
                    )
                }

                val backoff = TransportProtocol.nextBackoffMs(reconnectAttempt)
                reconnectAttempt += 1
                delay(backoff)
            }

            if (!shouldReconnect &&
                lastStatus.state != TransportClient.ConnectionState.AUTH_ERROR &&
                lastStatus.state != TransportClient.ConnectionState.ERROR
            ) {
                lastMacroStatus = null
                updateStatus(TransportClient.StatusSnapshot(mode = ConnectionMode.BLUETOOTH))
            }
        }
    }

    private fun writeLineBlocking(output: OutputStream, jsonLine: String) {
        val bytes = "$jsonLine\n".toByteArray(Charsets.UTF_8)
        synchronized(socketLock) {
            output.write(bytes)
            output.flush()
        }
    }

    private fun enqueueWrite(payload: JSONObject): Boolean {
        val output = synchronized(socketLock) { activeOutput } ?: return false
        val encoded = payload.toString()
        writeExecutor.execute {
            try {
                writeLineBlocking(output, encoded)
            } catch (_: IOException) {
                // Closing the socket wakes the blocking reader loop to trigger reconnect.
                closeActiveSocket()
            }
        }
        return true
    }

    private fun send(payload: JSONObject): Boolean {
        if (lastStatus.state != TransportClient.ConnectionState.CONNECTED) return false
        return enqueueWrite(payload)
    }

    private fun updateStatus(snapshot: TransportClient.StatusSnapshot) {
        lastStatus = snapshot
        mainHandler.post { listeners.forEach { it.onStatusChanged(snapshot) } }
    }

    override fun sendCopyPhone(): Boolean = send(TransportProtocol.buildCopyPhone())
    override fun sendOpenDetails(phone: String?): Boolean = send(TransportProtocol.buildOpenDetails(phone))
    override fun sendBackToCall(): Boolean = send(TransportProtocol.buildBackToCall())
    override fun sendMouseMove(dx: Int, dy: Int): Boolean {
        if (dx == 0 && dy == 0) return true
        return send(TransportProtocol.buildMouseMove(dx, dy))
    }
    override fun sendMouseClick(button: String, doubleClick: Boolean): Boolean =
        send(TransportProtocol.buildMouseClick(button, doubleClick))
    override fun sendScroll(dx: Int, dy: Int): Boolean {
        if (dx == 0 && dy == 0) return true
        return send(TransportProtocol.buildScroll(dx, dy))
    }
    override fun sendRunMacro(macro: CustomMacro): Boolean = send(TransportProtocol.buildRunMacro(macro))
    override fun sendStopMacro(): Boolean = send(TransportProtocol.buildStopMacro())
    override fun sendPickCoordinate(stepIndex: Int): String? {
        val reqId = TransportProtocol.newRequestId()
        return if (send(TransportProtocol.buildPickCoordinate(stepIndex, reqId))) reqId else null
    }
    override fun sendCancelPickCoordinate(): Boolean = send(TransportProtocol.buildCancelPickCoordinate())
    override fun sendSyncMacros(macros: List<CustomMacro>): Boolean = send(TransportProtocol.buildSyncMacros(macros))
}
