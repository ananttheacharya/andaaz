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
/** What [HttpRepository] needs from sign-in: [Auth] in the app, a fake in tests. */
interface Session {
    val enabled: Boolean
    /** Blocking; may refresh over the network. */
    fun idToken(): String?
    /** The stored ID token as is, no network; null when signed out. */
    fun storedToken(): String?
    fun signOut()
    /** Runs inside [signOut], whoever calls it (the button, a 401, a dead refresh token). */
    var onSignOut: () -> Unit
}

class Auth(context: Context, private val clientId: String, private val region: String = "ap-southeast-2") : Session {
    private val sp = context.getSharedPreferences("andaaz_auth", Context.MODE_PRIVATE)
    private val signed = MutableStateFlow(!enabled || sp.getString(REFRESH, null) != null)

    override val enabled: Boolean get() = clientId.isNotBlank()
    override var onSignOut: () -> Unit = {}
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
    fun signUp(email: String, password: String, name: String = ""): String? = attempt {
        val attrs = org.json.JSONArray().put(JSONObject().put("Name", "email").put("Value", email.trim()))
        if (name.isNotBlank()) attrs.put(JSONObject().put("Name", "name").put("Value", name.trim()))
        cognito("SignUp", JSONObject().put("ClientId", clientId).put("Username", email.trim()).put("Password", password)
            .put("UserAttributes", attrs))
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
    override fun idToken(): String? {
        if (!enabled) return null
        val token = sp.getString(ID, null)
        if (token != null && System.currentTimeMillis() < sp.getLong(EXPIRES, 0) - 300_000) return token
        val refresh = sp.getString(REFRESH, null) ?: return null
        return try {
            save(retryRefresh { initiate("REFRESH_TOKEN_AUTH", JSONObject().put("REFRESH_TOKEN", refresh)) })
            sp.getString(ID, null)
        } catch (e: CognitoError) {
            // Only a refresh token Cognito says is invalid or revoked ends the session. Throttling and other
            // hiccups keep it: the caller gets no token this time and tries again later.
            if (terminalRefreshError(e.message)) signOut()
            null
        } // IOException: offline, let the caller retry later
    }

    override fun storedToken(): String? = sp.getString(ID, null)

    /** Blocking. A current access token (for the account's own Cognito calls), refreshed when needed. */
    @Synchronized
    private fun accessToken(force: Boolean = false): String? {
        val token = sp.getString(ACCESS, null)
        if (!force && token != null && System.currentTimeMillis() < sp.getLong(EXPIRES, 0) - 300_000) return token
        val refresh = sp.getString(REFRESH, null) ?: return null
        save(initiate("REFRESH_TOKEN_AUTH", JSONObject().put("REFRESH_TOKEN", refresh)))
        return sp.getString(ACCESS, null)
    }

    /** Blocking. The account's name, email and phone from Cognito; null when offline or signed out. */
    fun profile(): Profile? = try {
        val user = cognito("GetUser", JSONObject().put("AccessToken", accessToken() ?: return null))
        val attrs = user.getJSONArray("UserAttributes")
        val map = (0 until attrs.length()).associate { attrs.getJSONObject(it).let { a -> a.getString("Name") to a.optString("Value") } }
        Profile(map["name"].orEmpty(), map["email"].orEmpty(), map["phone_number"].orEmpty())
    } catch (e: Exception) { // offline or a refused token: the screen shows what the stored token says
        null
    }

    /** Blocking. Save the full name and phone (E.164, "" removes it). Null on success, else the error type or "offline". */
    fun updateProfile(name: String, phone: String): String? = attempt {
        val token = accessToken() ?: throw CognitoError("NotAuthorizedException")
        val attrs = org.json.JSONArray().put(JSONObject().put("Name", "name").put("Value", name.trim()))
        if (phone.isNotBlank()) attrs.put(JSONObject().put("Name", "phone_number").put("Value", phone))
        cognito("UpdateUserAttributes", JSONObject().put("AccessToken", token).put("UserAttributes", attrs))
        if (phone.isBlank()) cognito("DeleteUserAttributes", JSONObject().put("AccessToken", token)
            .put("UserAttributeNames", org.json.JSONArray().put("phone_number")))
        accessToken(force = true) // a fresh ID token carries the new name
    }

    /** Blocking. Change the password; null on success. */
    fun changePassword(old: String, new: String): String? = attempt {
        cognito("ChangePassword", JSONObject().put("AccessToken", accessToken() ?: throw CognitoError("NotAuthorizedException"))
            .put("PreviousPassword", old).put("ProposedPassword", new))
    }

    /** Blocking. Email a code to reset a forgotten password. */
    fun forgotPassword(email: String): String? =
        attempt { cognito("ForgotPassword", JSONObject().put("ClientId", clientId).put("Username", email.trim())) }

    /** Blocking. Set the new password with the emailed code, then sign in with it. */
    fun resetPassword(email: String, code: String, password: String): String? =
        attempt { cognito("ConfirmForgotPassword", JSONObject().put("ClientId", clientId).put("Username", email.trim())
            .put("ConfirmationCode", code.trim()).put("Password", password)) } ?: signIn(email, password)

    /** Back to the sign-in screen (the button, a 401, or a refresh token that no longer works). */
    override fun signOut() {
        sp.edit().clear().apply()
        signed.value = !enabled
        onSignOut()
    }

    private fun save(result: JSONObject) {
        // A challenge (e.g. NEW_PASSWORD_REQUIRED for an admin-made user) has no tokens: set the password with the CLI.
        val r = result.optJSONObject("AuthenticationResult") ?: throw CognitoError(result.optString("ChallengeName", "challenge"))
        sp.edit()
            .putString(ID, r.getString("IdToken"))
            .putString(ACCESS, r.optString("AccessToken").takeIf { it.isNotEmpty() })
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


    private companion object {
        const val ID = "id_token"
        const val ACCESS = "access_token"
        const val REFRESH = "refresh_token"
        const val EXPIRES = "expires_at"
    }
}

/** Cognito refused (wrong password, unknown user, NEW_PASSWORD_REQUIRED...). Message is the error type. */
internal class CognitoError(type: String) : Exception(type)

/** Refresh errors that mean the refresh token itself is no good: sign out. Anything else (throttling) is temporary. */
internal fun terminalRefreshError(type: String?): Boolean = type in setOf(
    "NotAuthorizedException", "UserNotFoundException", "UserNotConfirmedException", "PasswordResetRequiredException",
)

/** Runs [refresh], retrying a temporary Cognito error up to [tries] times with a growing pause; rethrows the last one. */
internal fun <T> retryRefresh(tries: Int = 3, pause: (Long) -> Unit = { Thread.sleep(it) }, refresh: () -> T): T {
    var wait = 500L
    repeat(tries - 1) {
        try {
            return refresh()
        } catch (e: CognitoError) {
            if (terminalRefreshError(e.message)) throw e
            pause(wait)
            wait *= 2
        }
    }
    return refresh()
}

/** The account as Cognito holds it: what the profile screen edits. */
data class Profile(val name: String, val email: String, val phone: String)

/**
 * One claim ("email", "sub") of a Cognito ID token (a JWT), read without checking the signature. Only for
 * showing the email and for keeping each account's queued captures apart on this phone; the server trusts
 * nothing here, it verifies the token itself.
 */
internal fun claim(idToken: String?, name: String): String? = try {
    val payload = String(java.util.Base64.getUrlDecoder().decode(idToken!!.split('.')[1]), Charsets.UTF_8)
    JSONObject(payload).optString(name).takeIf { it.isNotEmpty() }
} catch (e: Exception) { // no token, not a JWT, or not JSON
    null
}
