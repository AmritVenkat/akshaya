package com.amrit.app

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.os.Bundle
import android.view.KeyEvent
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewAssetLoader
import java.io.ByteArrayInputStream

class MainActivity : AppCompatActivity() {
    private lateinit var web: WebView
    private lateinit var bridge: AmritBridge

    /** Lets the page reconnect as soon as Android has a network again (or Tailscale returns). */
    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) = bridge.networkAvailable()
    }

    /** Set by the page while Slides mode is open. */
    @Volatile var captureVolume = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        web.setBackgroundColor(Color.parseColor("#070A14"))
        val root = FrameLayout(this)
        root.addView(web)
        setContentView(root)

        // Android 15 draws edge to edge: keep the page clear of the bars and the keyboard.
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val i = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or
                    WindowInsetsCompat.Type.displayCutout() or
                    WindowInsetsCompat.Type.ime(),
            )
            view.setPadding(i.left, i.top, i.right, i.bottom)
            WindowInsetsCompat.CONSUMED
        }

        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true    // the page keeps its offline cache in localStorage
            allowFileAccess = false
            allowContentAccess = false
            @Suppress("DEPRECATION")
            allowFileAccessFromFileURLs = false
            @Suppress("DEPRECATION")
            allowUniversalAccessFromFileURLs = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setSupportMultipleWindows(false)
            setGeolocationEnabled(false)
        }

        val assets = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this))
            .build()

        web.webChromeClient = WebChromeClient()    // without one, confirm() is silently refused
        web.webViewClient = object : WebViewClient() {
            // Bundled files only: every other request gets an empty 403, never the network.
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                // Screen mode shows frames as data: images. They carry their own bytes.
                if (request.url.scheme == "data" && request.url.toString().startsWith("data:image/")) return null
                if (isAsset(request.url)) {
                    assets.shouldInterceptRequest(request.url)?.let { return it }
                }
                return WebResourceResponse(
                    "text/plain", "utf-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0)),
                )
            }

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url
                if (isAsset(url)) return false
                if (request.hasGesture() && url.scheme in setOf("http", "https", "mailto")) {
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, url).addCategory(Intent.CATEGORY_BROWSABLE))
                    } catch (e: ActivityNotFoundException) {
                        // no browser or mail app: nothing to do
                    }
                }
                return true
            }
        }

        bridge = AmritBridge(this, web)
        web.addJavascriptInterface(bridge, "AmritNative")

        // The page decides first (go back to Home); if it has nowhere to go, leave the app.
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                web.evaluateJavascript("!!(window.amrit&&window.amrit.back())") {
                    if (it != "true") moveTaskToBack(true)
                }
            }
        })

        web.loadUrl("https://$ASSET_HOST/assets/www/index.html")
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val name = when (event.keyCode) {
            KeyEvent.KEYCODE_VOLUME_UP -> "vol_up"
            KeyEvent.KEYCODE_VOLUME_DOWN -> "vol_down"
            else -> null
        }
        if (name == null || !captureVolume) return super.dispatchKeyEvent(event)
        if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) bridge.key(name)
        return true    // consumed: the phone's own volume does not change
    }

    private fun isAsset(url: Uri) =
        url.scheme == "https" && url.host == ASSET_HOST && url.path?.startsWith("/assets/www/") == true

    override fun onResume() {
        super.onResume()
        web.onResume()
        bridge.resumed()
        getSystemService(ConnectivityManager::class.java)?.registerDefaultNetworkCallback(network)
    }

    override fun onPause() {
        getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(network)
        web.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        bridge.close()
        web.destroy()
        super.onDestroy()
    }

    private companion object {
        const val ASSET_HOST = "appassets.androidplatform.net"
    }
}
