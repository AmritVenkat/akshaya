package com.amrit.app

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

data class Pairing(val host: String, val port: Int, val token: String, val laptopName: String)

/** Host, port and token, encrypted with a key held in the Android Keystore. */
class PairStore(private val context: Context) {
    private val prefs: SharedPreferences by lazy {
        try {
            open()
        } catch (e: Exception) {
            // The Keystore key is gone or the file is damaged: forget it, the user pairs again.
            context.deleteSharedPreferences(FILE)
            open()
        }
    }

    private fun open(): SharedPreferences = EncryptedSharedPreferences.create(
        context,
        FILE,
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )

    fun load(): Pairing? {
        val host = prefs.getString("host", null) ?: return null
        val token = prefs.getString("token", null) ?: return null
        return Pairing(host, prefs.getInt("port", 8765), token, prefs.getString("name", null) ?: "Laptop")
    }

    fun save(p: Pairing) {
        prefs.edit()
            .putString("host", p.host)
            .putInt("port", p.port)
            .putString("token", p.token)
            .putString("name", p.laptopName)
            .apply()
    }

    fun clear() {
        prefs.edit().clear().apply()
    }

    private companion object {
        const val FILE = "amrit_pairing"
    }
}
