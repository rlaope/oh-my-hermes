package dev.ohmyhermes.omher.mobile

import android.Manifest
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebView
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat

class MainActivity : TauriActivity() {
    // Phone chats push a history entry. Let Wry pop it before Android backgrounds the app.
    override val handleBackNavigation: Boolean = true

    private var pendingAudio: PermissionRequest? = null
    private var permissionPromptOpen = false
    private var shell: WebView? = null

    private val requestMicrophone = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        permissionPromptOpen = false
        val request = pendingAudio ?: return@registerForActivityResult
        pendingAudio = null
        val permitted = granted && isTrusted(request.origin) &&
            shell?.url?.let { isTrusted(Uri.parse(it)) } == true
        if (permitted) request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
        else request.deny()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
    }

    override fun onWebViewCreate(webView: WebView) {
        shell = webView
        // Wry installs its WebChromeClient after this callback returns.
        webView.post {
            if (shell !== webView || isDestroyed) return@post
            webView.webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest) {
                    if (request.resources.toList() != listOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE) ||
                        !isTrusted(request.origin) ||
                        webView.url?.let { isTrusted(Uri.parse(it)) } != true ||
                        permissionPromptOpen
                    ) {
                        request.deny()
                        return
                    }

                    if (ContextCompat.checkSelfPermission(
                            this@MainActivity,
                            Manifest.permission.RECORD_AUDIO,
                        ) == PackageManager.PERMISSION_GRANTED
                    ) {
                        request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                        return
                    }

                    pendingAudio = request
                    permissionPromptOpen = true
                    requestMicrophone.launch(Manifest.permission.RECORD_AUDIO)
                }

                override fun onPermissionRequestCanceled(request: PermissionRequest) {
                    if (pendingAudio === request) pendingAudio = null
                }
            }
        }
    }

    override fun onDestroy() {
        pendingAudio = null
        shell = null
        super.onDestroy()
    }

    private fun isTrusted(uri: Uri): Boolean =
        uri.scheme == "http" && uri.encodedAuthority == "tauri.localhost"
}
