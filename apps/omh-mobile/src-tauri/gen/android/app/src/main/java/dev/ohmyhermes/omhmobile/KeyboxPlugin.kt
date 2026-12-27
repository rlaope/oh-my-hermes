package dev.ohmyhermes.omhmobile

import android.app.Activity
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Base64
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.security.KeyStore
import javax.crypto.BadPaddingException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

@InvokeArg
class KeyboxArgs {
  lateinit var text: String
}

/** Nothing on this phone can open what was sealed. */
private class Lost : Exception("the key that sealed it is gone")

/**
 * Encrypts the app's SSH key for its file (keybox.rs) with an AES key that the Android Keystore makes and never gives
 * out. Called from Rust only. Nothing is deleted here when a key does not open: the person decides on the setup screen.
 */
@TauriPlugin
class KeyboxPlugin(activity: Activity) : Plugin(activity) {
  @Command
  fun seal(invoke: Invoke) = answer(invoke) { text ->
    val cipher = Cipher.getInstance(CIPHER)
    cipher.init(Cipher.ENCRYPT_MODE, newKey())
    Base64.encodeToString(cipher.iv + cipher.doFinal(text.toByteArray()), Base64.NO_WRAP)
  }

  @Command
  fun open(invoke: Invoke) = answer(invoke) { sealed ->
    val bytes = try {
      Base64.decode(sealed, Base64.NO_WRAP)
    } catch (_: IllegalArgumentException) {
      throw Lost()
    }
    if (bytes.size <= IV_BYTES) throw Lost()
    val key = KeyStore.getInstance(STORE).apply { load(null) }.getKey(ALIAS, null) as? SecretKey ?: throw Lost()
    val cipher = Cipher.getInstance(CIPHER)
    cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, bytes, 0, IV_BYTES))
    String(cipher.doFinal(bytes, IV_BYTES, bytes.size - IV_BYTES))
  }

  private fun answer(invoke: Invoke, work: (String) -> String) {
    try {
      val text = work(invoke.parseArgs(KeyboxArgs::class.java).text)
      invoke.resolve(JSObject().apply { put("text", text) })
    } catch (e: Exception) {
      // any other error may pass, UnrecoverableKeyException too: Android also throws it for a Keystore that failed once
      val lost = e is Lost || e is KeyPermanentlyInvalidatedException || e is BadPaddingException
      invoke.reject("Android Keystore: ${e.javaClass.simpleName}", if (lost) "lost" else "failed")
    }
  }

  /** Takes the place of the one before it. */
  private fun newKey(): SecretKey =
    KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE).run {
      init(
        KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
          .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
          .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
          .setKeySize(256)
          .build()
      )
      generateKey()
    }

  private companion object {
    const val STORE = "AndroidKeyStore"
    const val ALIAS = "chat-key"
    const val CIPHER = "AES/GCM/NoPadding"
    const val IV_BYTES = 12
    const val TAG_BITS = 128
  }
}
