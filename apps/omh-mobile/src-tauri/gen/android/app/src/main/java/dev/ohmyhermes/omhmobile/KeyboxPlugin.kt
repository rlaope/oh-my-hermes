package dev.ohmyhermes.omhmobile

import android.app.Activity
import android.app.KeyguardManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.security.keystore.UserNotAuthenticatedException
import android.util.Base64
import android.view.View
import android.view.WindowManager
import android.webkit.WebView
import androidx.activity.result.ActivityResult
import androidx.appcompat.app.AppCompatActivity
import app.tauri.annotation.ActivityCallback
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import app.tauri.plugin.PluginManager
import java.security.KeyStore
import javax.crypto.BadPaddingException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

@InvokeArg
class KeyboxArgs {
  lateinit var text: String
  var lock: Boolean = false
}

/** Nothing on this phone can open what was sealed. */
private class Lost : Exception("the key that sealed it is gone")

/**
 * Encrypts the app's SSH key for its file (keybox.rs) with an AES key that the Android Keystore makes and never gives
 * out. Called from Rust only. Nothing is deleted here when a key does not open: the person decides on the setup screen.
 *
 * With the app lock on, Android lets the app use that AES key only for a few seconds after the person has given the
 * fingerprint or the screen lock, and throws it away when the phone's screen lock is removed.
 */
@TauriPlugin
class KeyboxPlugin(private val firstScreen: Activity) : Plugin(firstScreen) {
  // Tauri makes one plugin object for the whole process, so the times below outlive a screen that Android makes anew
  // (another text size, for example). The screen and its page do not: ask for them each time.
  private val screen: Activity get() = PluginManager.activity ?: firstScreen
  private val page: WebView? get() = (screen as? MainActivity)?.webView
  private var lockIsOn = false
  private var leftAt: Long? = null
  private var awayTooLong = false

  @Command
  fun seal(invoke: Invoke) = answer(invoke) { args ->
    val cipher = Cipher.getInstance(CIPHER)
    cipher.init(Cipher.ENCRYPT_MODE, newKey(args.lock))
    Base64.encodeToString(cipher.iv + cipher.doFinal(args.text.toByteArray()), Base64.NO_WRAP)
  }

  @Command
  fun open(invoke: Invoke) = answer(invoke) { args ->
    val bytes = try {
      Base64.decode(args.text, Base64.NO_WRAP)
    } catch (_: IllegalArgumentException) {
      throw Lost()
    }
    if (bytes.size <= IV_BYTES) throw Lost()
    val key = store().getKey(alias(args.lock), null) as? SecretKey ?: throw Lost()
    val cipher = Cipher.getInstance(CIPHER)
    cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, bytes, 0, IV_BYTES))
    String(cipher.doFinal(bytes, IV_BYTES, bytes.size - IV_BYTES))
  }

  /** The file sealed last is in place. */
  @Command
  fun settled(invoke: Invoke) = answer(invoke) { args ->
    lockIsOn = args.lock
    // no picture of the chat in the list of recent apps; before Android 13 that also blocks screenshots
    if (Build.VERSION.SDK_INT >= 33) screen.setRecentsScreenshotEnabled(!args.lock)
    else screen.window.setFlags(if (args.lock) WindowManager.LayoutParams.FLAG_SECURE else 0, WindowManager.LayoutParams.FLAG_SECURE)
    store().deleteEntry(alias(!args.lock))
    ""
  }

  /** Asks for the phone's fingerprint or its screen lock. */
  @Command
  fun confirm(invoke: Invoke) {
    val title = invoke.parseArgs(KeyboxArgs::class.java).text
    val keyguard = screen.getSystemService(KeyguardManager::class.java)
    if (!keyguard.isDeviceSecure) return invoke.reject("no screen lock", "no_screen_lock")
    if (Build.VERSION.SDK_INT < 30) {
      @Suppress("DEPRECATION")
      return startActivityForResult(invoke, keyguard.createConfirmDeviceCredentialIntent(title, null), "confirmed")
    }
    BiometricPrompt.Builder(screen).setTitle(title).setAllowedAuthenticators(BIOMETRIC_STRONG or DEVICE_CREDENTIAL).build()
      .authenticate(CancellationSignal(), screen.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
        override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = done(invoke, "")
        override fun onAuthenticationError(code: Int, message: CharSequence) = invoke.reject("not unlocked", "locked")
      })
  }

  @ActivityCallback
  fun confirmed(invoke: Invoke, result: ActivityResult) {
    if (result.resultCode == Activity.RESULT_OK) done(invoke, "") else invoke.reject("not unlocked", "locked")
  }

  /** Once per long absence; Rust has locked the app by the time the page asks for anything else. */
  @Command
  fun awayTooLong(invoke: Invoke) {
    val left = leftAt // still set when the page asks before `onResume`
    done(invoke, if (awayTooLong || left != null && tooLong(left)) "yes" else "no")
    awayTooLong = false
    page?.visibility = View.VISIBLE
  }

  override fun onStop(activity: AppCompatActivity) {
    leftAt = SystemClock.elapsedRealtime()
    if (lockIsOn) page?.visibility = View.INVISIBLE
  }

  override fun onResume(activity: AppCompatActivity) {
    val left = leftAt ?: return
    leftAt = null
    if (!lockIsOn) return
    if (!tooLong(left)) {
      page?.visibility = View.VISIBLE
      return
    }
    // stays hidden until the app's first page has asked `awayTooLong`
    awayTooLong = true
    page?.evaluateJavascript("location.replace('/index.html')", null)
  }

  private fun tooLong(left: Long) = SystemClock.elapsedRealtime() - left >= AWAY_MS

  private fun answer(invoke: Invoke, work: (KeyboxArgs) -> String) {
    try {
      done(invoke, work(invoke.parseArgs(KeyboxArgs::class.java)))
    } catch (e: Exception) {
      // any other error may pass, UnrecoverableKeyException too: Android also throws it for a Keystore that failed once
      val code = when (e) {
        is UserNotAuthenticatedException -> "locked"
        is Lost, is KeyPermanentlyInvalidatedException, is BadPaddingException -> "lost"
        else -> "failed"
      }
      invoke.reject("Android Keystore: ${e.javaClass.simpleName}", code)
    }
  }

  private fun done(invoke: Invoke, text: String) = invoke.resolve(JSObject().apply { put("text", text) })

  private fun store() = KeyStore.getInstance(STORE).apply { load(null) }

  /** Takes the place of the one before it with the same name. */
  private fun newKey(lock: Boolean): SecretKey =
    KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE).run {
      val spec = KeyGenParameterSpec.Builder(alias(lock), KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
        .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
        .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
        .setKeySize(256)
      if (lock) {
        spec.setUserAuthenticationRequired(true)
        if (Build.VERSION.SDK_INT >= 30) {
          spec.setUserAuthenticationParameters(CONFIRMED_S, KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
        } else {
          @Suppress("DEPRECATION")
          spec.setUserAuthenticationValidityDurationSeconds(CONFIRMED_S)
        }
      }
      init(spec.build())
      generateKey()
    }

  private companion object {
    const val STORE = "AndroidKeyStore"
    const val CIPHER = "AES/GCM/NoPadding"
    const val IV_BYTES = 12
    const val TAG_BITS = 128
    /** How long the key opens after the person has unlocked the app. */
    const val CONFIRMED_S = 10
    /** AWAY in lib.rs. */
    const val AWAY_MS = 120_000L
    fun alias(lock: Boolean) = if (lock) "chat-key-locked" else "chat-key"
  }
}
