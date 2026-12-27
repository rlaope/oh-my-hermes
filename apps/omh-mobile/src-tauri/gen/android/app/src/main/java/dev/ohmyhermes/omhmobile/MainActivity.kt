package dev.ohmyhermes.omhmobile

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.FileObserver
import android.provider.Settings
import android.webkit.JavascriptInterface
import android.webkit.WebView
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicReference

class MainActivity : TauriActivity() {
  /** The screen a widget tap asked for, until the page takes it (src/App.tsx). */
  private val launchTarget = AtomicReference<String?>(null)
  /** omher's connection code, until the setup screen takes it. */
  private val connectionCode = AtomicReference<String?>(null)
  var webView: WebView? = null
    private set
  private var snapshotWatch: FileObserver? = null
  private val networkQuestion = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
    webView?.evaluateJavascript("window.dispatchEvent(new Event('omh-network'))", null)
  }

  override fun onCreate(savedInstanceState: Bundle?) {
    // Bar icons for the phone's own light or dark theme until the page says otherwise (`setPageLook`).
    enableEdgeToEdge(SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT), SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT))
    super.onCreate(savedInstanceState)
    // Edge to edge, the window no longer shrinks for the soft keyboard, and the WebView does not report every system bar
    // as a safe area. Keep the page clear of all of them: pad the content by the bars and the cutout (the keyboard at
    // the bottom when it is up) and hand the page no insets; the padding shows this view's background, the page colour.
    ViewCompat.setOnApplyWindowInsetsListener(findViewById(android.R.id.content)) { v, insets ->
      val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
      v.setPadding(bars.left, bars.top, bars.right, maxOf(bars.bottom, insets.getInsets(WindowInsetsCompat.Type.ime()).bottom))
      WindowInsetsCompat.CONSUMED
    }
    if (savedInstanceState == null) takeLaunch(intent)
    // Each snapshot the app writes (atomically: a temporary name renamed into place) re-draws the widgets, and so does
    // deleting it ("Forget this computer").
    @Suppress("DEPRECATION")
    snapshotWatch = object : FileObserver(applicationInfo.dataDir, CLOSE_WRITE or MOVED_TO or DELETE) {
      override fun onEvent(event: Int, path: String?) {
        if (path == OmhWidget.SNAPSHOT_FILE) refreshAllWidgets(applicationContext)
      }
    }.also { it.startWatching() }
  }

  override fun onNewIntent(intent: Intent) {
    super.onNewIntent(intent)
    if (takeLaunch(intent)) webView?.evaluateJavascript("window.dispatchEvent(new Event('omh-launch'))", null)
  }

  override fun onWebViewCreate(webView: WebView) {
    this.webView = webView
    webView.addJavascriptInterface(PageBridge(), "omhAndroid")
    // Keys go to the focused view. A window opened by a tap is in touch mode, where Android focuses no view, and the
    // WebView takes the focus only from a tap the page lets through.
    webView.isFocusableInTouchMode = true
    webView.post {
      webView.requestFocus()
      // until a page has drawn, the colour behind it shows: the window's, or the page before it (`setPageLook`)
      webView.setBackgroundColor(Color.TRANSPARENT)
    }
  }

  override fun onDestroy() {
    snapshotWatch?.stopWatching()
    snapshotWatch = null
    super.onDestroy()
  }

  /** This activity is exported (the launcher starts it), so a target counts only with the widget's token. A connection
   *  code may come from anywhere: it opens the setup screen, which shows what it says and asks. */
  private fun takeLaunch(intent: Intent?): Boolean {
    if (intent == null || intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return false
    if (intent.action == Intent.ACTION_VIEW && intent.data?.scheme == "omhmobile") {
      connectionCode.set(intent.dataString?.take(2048))
      launchTarget.set("setup")
      return true
    }
    val target = intent.getStringExtra(OmhWidget.EXTRA_OPEN)
    val token = intent.getStringExtra(OmhWidget.EXTRA_TOKEN)
    intent.removeExtra(OmhWidget.EXTRA_OPEN)
    intent.removeExtra(OmhWidget.EXTRA_TOKEN)
    if (target == null || token == null) return false
    if (!MessageDigest.isEqual(token.toByteArray(), OmhWidget.launchToken(this).toByteArray())) return false
    launchTarget.set(target)
    return true
  }

  /** Only the app's own pages load in this WebView (src-tauri/src/lib.rs, `own_page`), so only they can call this. */
  inner class PageBridge {
    @JavascriptInterface
    fun takeLaunchTarget(): String? = launchTarget.getAndSet(null)

    @JavascriptInterface
    fun takeConnectionCode(): String? = connectionCode.getAndSet(null)

    /** Opens a web link of a chat in the browser. False when it is not one, or no app takes it. */
    @JavascriptInterface
    fun openLink(url: String): Boolean {
      val uri = Uri.parse(url)
      if (uri.scheme?.lowercase() !in setOf("http", "https") || uri.host.isNullOrEmpty()) return false
      return try {
        startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        true
      } catch (_: ActivityNotFoundException) {
        false
      }
    }

    /** Android 17 keeps an app from the home network until the person allows it; older ones have no such permission. */
    @JavascriptInterface
    fun mayReachNetwork(): Boolean =
      Build.VERSION.SDK_INT < 37 || checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED

    /** Android answers by itself, without a question, once the person has refused it for good. */
    @JavascriptInterface
    fun askNetwork() = runOnUiThread { networkQuestion.launch(Manifest.permission.ACCESS_LOCAL_NETWORK) }

    @JavascriptInterface
    fun openAppSettings() = runOnUiThread {
      startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
    }

    /** The page's colour behind the system bars, with dark icons on a light page. */
    @JavascriptInterface
    fun setPageLook(red: Int, green: Int, blue: Int, light: Boolean) = runOnUiThread {
      findViewById<android.view.View>(android.R.id.content).setBackgroundColor(Color.rgb(red, green, blue))
      WindowCompat.getInsetsController(window, window.decorView).apply {
        isAppearanceLightStatusBars = light
        isAppearanceLightNavigationBars = light
      }
    }
  }
}
