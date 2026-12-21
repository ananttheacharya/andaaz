package app.andaaz.data

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Cognito sign-in without the Amplify SDK: InitiateAuth over HTTPS, tokens kept in private prefs.
 * [clientId] empty means the API has no sign-in (local development) and every call goes out bare.
 */
class Auth(context: Context, private val clientId: String, private val region: String = "ap-southeast-2") {
    private val sp = context.getSharedPreferences("andaaz_auth", Context.MODE_PRIVATE)
    private val signed = MutableStateFlow(!enabled || sp.getString(REFRESH, null) != null)

    val enabled: Boolean get() = clientId.isNotBlank()
    /** False when the user must see the sign-in screen. */
    val signedIn: StateFlow<Boolean> = signed.asStateFlow()

    /** Blocking. Returns null on success, or a short reason for the sign-in screen. */
    fun signIn(email: String, password: String): String? = try {
        save(initiate("USER_PASSWORD_AUTH", JSONObject().put("USERNAME", email.trim()).put("PASSWORD", password)))
        null
    } catch (e: CognitoError) {
        e.message
    } catch (e: IOException) {
        "offline"
    }

    /** Blocking. Create an account (any email); Cognito emails a 6-digit code. Null, "offline" or the Cognito error type. */
    fun signUp(email: String, password: String): String? = attempt {
        cognito("SignUp", JSONObject().put("ClientId", clientId).put("Username", email.trim()).put("Password", password)
            .put("UserAttributes", org.json.JSONArray().put(JSONObject().put("Name", "email").put("Value", email.trim()))))
    }

    /** Blocking. Confirm the account with the emailed code, then sign in. */
    fun confirm(email: String, code: String, password: String): String? =
        attempt { cognito("ConfirmSignUp", JSONObject().put("ClientId", clientId).put("Username", email.trim()).put("ConfirmationCode", code.trim())) }
            ?: signIn(email, password)

    /** Blocking. Email a fresh code. */
    fun resendCode(email: String): String? =
        attempt { cognito("ResendConfirmationCode", JSONObject().put("ClientId", clientId).put("Username", email.trim())) }

    private inline fun attempt(block: () -> Unit): String? = try {
        block()
        null
    } catch (e: CognitoError) {
        e.message
    } catch (e: IOException) {
        "offline"
    }

    /** Blocking. A current ID token, refreshed when it is within 5 minutes of expiry; null when signed out. */
    @Synchronized
    fun idToken(): String? {
        if (!enabled) return null
        val token = sp.getString(ID, null)
        if (token != null && System.currentTimeMillis() < sp.getLong(EXPIRES, 0) - 300_000) return token
        val refresh = sp.getString(REFRESH, null) ?: return null
        return try {
            save(initiate("REFRESH_TOKEN_AUTH", JSONObject().put("REFRESH_TOKEN", refresh)))
            sp.getString(ID, null)
        } catch (e: CognitoError) {
            signOut() // refresh token revoked or expired
            null
        } // IOException: offline, let the caller retry later
    }

    /** The server said 401: the token is no good, ask for sign-in again. */
    /** The signed-in email, read from the stored ID token; null when signed out. */
    fun email(): String? = emailOf(sp.getString(ID, null))

    fun signOut() {
        sp.edit().clear().apply()
        signed.value = !enabled
    }

    private fun save(result: JSONObject) {
        // A challenge (e.g. NEW_PASSWORD_REQUIRED for an admin-made user) has no tokens: set the password with the CLI.
        val r = result.optJSONObject("AuthenticationResult") ?: throw CognitoError(result.optString("ChallengeName", "challenge"))
        sp.edit()
            .putString(ID, r.getString("IdToken"))
            .putLong(EXPIRES, System.currentTimeMillis() + r.getLong("ExpiresIn") * 1000)
            // A refresh doesn't return a new refresh token: keep the old one.
            .apply { if (r.has("RefreshToken")) putString(REFRESH, r.getString("RefreshToken")) }
            .apply()
        signed.value = true
    }

    private fun initiate(flow: String, params: JSONObject): JSONObject =
        cognito("InitiateAuth", JSONObject().put("AuthFlow", flow).put("ClientId", clientId).put("AuthParameters", params))

    private fun cognito(action: String, body: JSONObject): JSONObject {
        val conn = URL("https://cognito-idp.$region.amazonaws.com/").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 20_000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/x-amz-json-1.1")
            conn.setRequestProperty("X-Amz-Target", "AWSCognitoIdentityProviderService.$action")
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
            if (conn.responseCode in 200..299) return JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
            val err = runCatching { JSONObject(conn.errorStream.bufferedReader().use { it.readText() }) }.getOrNull()
            if (conn.responseCode in 400..499 && err != null) throw CognitoError(err.optString("__type").substringAfterLast('#'))
            throw IOException("Cognito HTTP ${conn.responseCode}")
        } finally {
            conn.disconnect()
        }
    }

    /** Cognito refused (wrong password, unknown user, NEW_PASSWORD_REQUIRED...). Message is the error type. */
    private class CognitoError(type: String) : Exception(type)

    private companion object {
        const val ID = "id_token"
        const val REFRESH = "refresh_token"
        const val EXPIRES = "expires_at"
    }
}

/** The "email" claim of a Cognito ID token (a JWT), without checking it: it is only shown, never trusted. */
internal fun emailOf(idToken: String?): String? = try {
    val payload = String(java.util.Base64.getUrlDecoder().decode(idToken!!.split('.')[1]))
    Regex("\"email\"\\s*:\\s*\"([^\"]+)\"").find(payload)?.groupValues?.get(1)
} catch (e: RuntimeException) {
    null
}
