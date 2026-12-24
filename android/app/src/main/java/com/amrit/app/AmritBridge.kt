package com.amrit.app

import android.content.pm.ActivityInfo
import android.net.Uri
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.view.WindowManager
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.util.concurrent.ConcurrentHashMap

/**
 * `AmritNative` in the page. All network traffic of the app goes through here; the token
 * never reaches JavaScript and is never logged.
 *
 * Results come back on the main thread as `window.amrit.onLine(callId, line)`, then
 * `window.amrit.onEnd(callId, errorOrNull)`; pairing ends with `window.amrit.onPair(errorOrNull)`.
 */
class AmritBridge(private val activity: MainActivity, private val web: WebView) {
    private val store = PairStore(activity.applicationContext)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private class Call {
        @Volatile var job: Job? = null
        @Volatile var conn: HttpURLConnection? = null
        @Volatile var cancelled = false
    }

    private val calls = ConcurrentHashMap<String, Call>()

    @Volatile private var closed = false

    private class Failure(val code: String) : IOException(code)

    // ---- pairing -----------------------------------------------------------------------

    @JavascriptInterface
    fun pairFromText(text: String) {
        scope.launch { onPair(pair(text)) }
    }

    @JavascriptInterface
    fun scanAndPair() {
        activity.runOnUiThread {
            val options = GmsBarcodeScannerOptions.Builder()
                .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
                .build()
            GmsBarcodeScanning.getClient(activity, options).startScan()
                .addOnSuccessListener { pairFromText(it.rawValue ?: "") }
                .addOnCanceledListener { onPair("cancelled") }
                .addOnFailureListener { onPair("scanner") }
        }
    }

    /** null on success, else an error code. */
    private fun pair(text: String): String? {
        val uri = Uri.parse(text.trim())
        if (uri.scheme != "amrit" || uri.host != "pair") return "bad_code_text"
        val host = uri.getQueryParameter("h") ?: return "bad_code_text"
        val port = uri.getQueryParameter("p")?.toIntOrNull() ?: return "bad_code_text"
        val code = uri.getQueryParameter("c")?.takeIf { it.isNotEmpty() } ?: return "bad_code_text"
        val name = uri.getQueryParameter("n")?.take(60) ?: "Laptop"
        if (!LaptopHost.isAllowed(host) || !LaptopHost.isAllowedPort(port)) return "bad_host"
        var conn: HttpURLConnection? = null
        return try {
            conn = open(host, port, "/v1/pair")
            conn.readTimeout = REPLY_TIMEOUT_MS
            send(conn, JSONObject().put("code", code).put("device", Build.MODEL.take(40)))
            val status = conn.responseCode
            when {
                status == 200 -> {
                    val body = conn.inputStream.bufferedReader().use { it.readText() }
                    val token = JSONObject(body).getString("token")
                    store.save(Pairing(host, port, token, name))
                    null
                }
                status == 409 -> "too_many_devices"
                status == 429 -> "banned"
                status == 503 -> "local-only"
                else -> "pair_refused"
            }
        } catch (e: IOException) {
            "unreachable"
        } catch (e: Exception) {
            "bad_reply"
        } finally {
            conn?.disconnect()
        }
    }

    @JavascriptInterface
    fun status(): String {
        val p = store.load()
        return JSONObject()
            .put("paired", p != null)
            .put("laptopName", p?.laptopName ?: "")
            .put("host", p?.host ?: "")
            .put("version", BuildConfig.VERSION_NAME)
            .toString()
    }

    @JavascriptInterface
    fun unpair() {
        cancelAll()
        store.clear()
    }

    // ---- phone hardware ----------------------------------------------------------------

    /** A short haptic tick, never longer than 100 ms. */
    @JavascriptInterface
    fun vibrate(ms: Int) {
        val vibrator = if (Build.VERSION.SDK_INT >= 31) {
            activity.getSystemService(VibratorManager::class.java)?.defaultVibrator
        } else {
            activity.getSystemService(Vibrator::class.java)
        }
        vibrator?.vibrate(
            VibrationEffect.createOneShot(ms.coerceIn(1, 100).toLong(), VibrationEffect.DEFAULT_AMPLITUDE),
        )
    }

    @JavascriptInterface
    fun keepAwake(on: Boolean) = activity.runOnUiThread {
        if (on) activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    /** true: landscape either way up. false: back to following the phone. */
    @JavascriptInterface
    fun setLandscape(on: Boolean) = activity.runOnUiThread {
        activity.requestedOrientation =
            if (on) ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            else ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
    }

    /** Hides the status and navigation bars; a swipe shows them for a moment. */
    @JavascriptInterface
    fun immersive(on: Boolean) = activity.runOnUiThread {
        val bars = WindowCompat.getInsetsController(activity.window, web)
        bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        if (on) bars.hide(WindowInsetsCompat.Type.systemBars())
        else bars.show(WindowInsetsCompat.Type.systemBars())
    }

    /** While on, the volume keys reach the page as onKey('vol_up' | 'vol_down'). */
    @JavascriptInterface
    fun captureVolumeKeys(on: Boolean) {
        activity.captureVolume = on
    }

    fun key(name: String) = js("onKey(${quote(name)})")

    fun resumed() = js("onResume()")

    fun networkAvailable() = js("onNetwork()")

    // ---- calls -------------------------------------------------------------------------

    @JavascriptInterface
    fun call(callId: String, method: String, paramsJson: String) {
        start(callId, "/v1/call") {
            JSONObject().put("method", method).put("params", JSONObject(paramsJson))
        }
    }

    /** GET /v1/methods: one line, then onEnd. */
    @JavascriptInterface
    fun methods(callId: String) {
        start(callId, "/v1/methods", null)
    }

    @JavascriptInterface
    fun cancel(callId: String) {
        val c = calls.remove(callId) ?: return
        c.cancelled = true
        c.job?.cancel()
        scope.launch { c.conn?.disconnect() }   // unblocks a read that is waiting
        onEnd(callId, "cancelled")
    }

    fun cancelAll() {
        calls.keys.toList().forEach { cancel(it) }
    }

    fun close() {
        closed = true    // the WebView is going away: no more callbacks
        cancelAll()
    }

    private fun start(callId: String, path: String, body: (() -> JSONObject)?) {
        val call = Call()
        if (calls.putIfAbsent(callId, call) != null) return
        call.job = scope.launch {
            var error: String? = null
            try {
                val p = store.load() ?: throw Failure("unpaired")
                if (!LaptopHost.isAllowed(p.host) || !LaptopHost.isAllowedPort(p.port)) {
                    throw Failure("bad_host")
                }
                val conn = open(p.host, p.port, path)
                call.conn = conn
                if (call.cancelled) return@launch
                conn.setRequestProperty("Authorization", "Bearer " + p.token)
                if (body == null) {
                    conn.readTimeout = REPLY_TIMEOUT_MS
                } else {
                    conn.readTimeout = 0    // streams: no limit, cancel() ends them
                    send(conn, body())
                }
                val status = conn.responseCode
                if (status != 200) throw Failure(errorCode(status))
                conn.inputStream.bufferedReader(Charsets.UTF_8).use { reader ->
                    while (true) {
                        val line = reader.readLine() ?: break
                        ensureActive()
                        if (line.isNotBlank() && !call.cancelled) onLine(callId, line)
                    }
                }
            } catch (e: Failure) {
                error = e.code
            } catch (e: IOException) {
                error = "unreachable"
            } catch (e: Exception) {
                error = "bad_request"
            } finally {
                call.conn?.disconnect()
                // cancel() has already answered for a cancelled call
                if (calls.remove(callId, call)) onEnd(callId, error)
            }
        }
    }

    private fun errorCode(status: Int) = when (status) {
        401 -> "unpaired"
        403 -> "not_allowed"
        429 -> "banned"
        503 -> "local-only"
        else -> "http_$status"
    }

    private fun open(host: String, port: Int, path: String): HttpURLConnection {
        if (!LaptopHost.isAllowed(host) || !LaptopHost.isAllowedPort(port)) throw Failure("bad_host")
        val conn = URL("http", host, port, path).openConnection(Proxy.NO_PROXY) as HttpURLConnection
        conn.instanceFollowRedirects = false    // a redirect could point outside the tailnet
        conn.connectTimeout = CONNECT_TIMEOUT_MS
        conn.useCaches = false
        return conn
    }

    private fun send(conn: HttpURLConnection, json: JSONObject) {
        val bytes = json.toString().toByteArray(Charsets.UTF_8)
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.setFixedLengthStreamingMode(bytes.size)
        conn.outputStream.use { it.write(bytes) }
    }

    // ---- back to the page --------------------------------------------------------------

    private fun onLine(callId: String, line: String) =
        js("onLine(${quote(callId)},${quote(line)})")

    private fun onEnd(callId: String, error: String?) =
        js("onEnd(${quote(callId)},${error?.let { quote(it) } ?: "null"})")

    private fun onPair(error: String?) =
        js("onPair(${error?.let { quote(it) } ?: "null"})")

    private fun quote(s: String): String =
        JSONObject.quote(s).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")

    private fun js(expr: String) {
        if (closed) return
        web.post { if (!closed) web.evaluateJavascript("window.amrit&&window.amrit.$expr", null) }
    }

    private companion object {
        const val CONNECT_TIMEOUT_MS = 8_000
        const val REPLY_TIMEOUT_MS = 20_000
    }
}
