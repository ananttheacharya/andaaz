package app.andaaz.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import app.andaaz.ui.components.HeroArt
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.andaaz.R
import app.andaaz.data.Auth
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.Steam
import app.andaaz.ui.components.rajai
import app.andaaz.ui.theme.AndaazColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Once per phone, before the welcome screen, when the server has Cognito sign-in on. */
@Composable
fun SignInScreen(auth: Auth) {
    val scope = rememberCoroutineScope()
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var mode by remember { mutableStateOf(Mode.SignIn) }
    var code by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    val context = androidx.compose.ui.platform.LocalContext.current
    val wrong = stringResource(R.string.signin_wrong)
    val offline = stringResource(R.string.signin_offline)
    val colors = OutlinedTextFieldDefaults.colors(
        focusedTextColor = AndaazColors.Text, unfocusedTextColor = AndaazColors.Text,
        focusedBorderColor = AndaazColors.Accent, unfocusedBorderColor = AndaazColors.Sub,
        focusedLabelColor = AndaazColors.Accent, unfocusedLabelColor = AndaazColors.Sub, cursorColor = AndaazColors.Accent,
    )
    fun ready() = email.isNotBlank() && when (mode) {
        Mode.Forgot -> true
        Mode.Code -> password.isNotBlank() && code.length == 6
        Mode.Reset -> password.isNotBlank() && code.length == 6
        else -> password.isNotBlank()
    }
    fun submit() {
        if (busy || !ready()) return
        busy = true; error = null
        scope.launch {
            val reason = withContext(Dispatchers.IO) {
                when (mode) {
                    Mode.SignIn -> auth.signIn(email, password)
                    Mode.SignUp -> auth.signUp(email, password, name)
                    Mode.Code -> auth.confirm(email, code, password)
                    Mode.Forgot -> auth.forgotPassword(email)
                    Mode.Reset -> auth.resetPassword(email, code, password) // signs in with the new password
                }
            }
            busy = false
            when {
                reason == null && mode == Mode.SignUp -> mode = Mode.Code // signed in comes after the code
                reason == null && mode == Mode.Forgot -> { mode = Mode.Reset; password = ""; code = "" }
                reason == "UserNotConfirmedException" -> { // made an account earlier, never entered the code
                    mode = Mode.Code
                    withContext(Dispatchers.IO) { auth.resendCode(email) }
                }
                reason != null -> error = authError(reason)?.let { context.getString(it) } ?: if (reason == "offline") offline else wrong
            }
        }
    }

    // Scrolls, so "Create an account" stays reachable on short screens and with the keyboard up.
    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).imePadding().verticalScroll(rememberScrollState())
        .padding(horizontal = 24.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Logo()
        HeroArt(Modifier.fillMaxWidth().height(180.dp))
        val heading = when (mode) {
            Mode.SignIn -> R.string.signin_sub; Mode.SignUp -> R.string.signup_sub; Mode.Code -> R.string.code_sub
            Mode.Forgot, Mode.Reset -> R.string.forgot_sub
        }
        Text(stringResource(heading), color = AndaazColors.Text,
            style = MaterialTheme.typography.headlineMedium.copy(fontWeight = FontWeight.SemiBold))
        Spacer(Modifier.height(4.dp))
        OutlinedTextField(email, { email = it }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
            label = { Text(stringResource(R.string.signin_email)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Next))
        if (mode == Mode.SignUp) OutlinedTextField(name, { name = it.take(60) }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
            label = { Text(stringResource(R.string.profile_name)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text, imeAction = ImeAction.Next))
        if (mode == Mode.Code || mode == Mode.Reset) {
            Text(stringResource(if (mode == Mode.Reset) R.string.reset_title else R.string.code_title, email.trim()),
                color = AndaazColors.Sub, style = MaterialTheme.typography.bodyLarge)
            OutlinedTextField(code, { code = it.filter(Char::isDigit).take(6) }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
                label = { Text(stringResource(R.string.code_label)) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword, imeAction = ImeAction.Done),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { submit() }))
        }
        if (mode != Mode.Code && mode != Mode.Forgot) OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
            label = { Text(stringResource(if (mode == Mode.Reset) R.string.profile_new_password else R.string.signin_password)) },
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
            keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { submit() }))
        if (mode == Mode.SignUp || mode == Mode.Reset) Text(stringResource(R.string.signup_rule), color = AndaazColors.Sub, style = MaterialTheme.typography.bodyMedium)
        error?.let { Text(it, color = AndaazColors.Rec, style = MaterialTheme.typography.bodyLarge) }
        Spacer(Modifier.height(4.dp))
        val go = when (mode) {
            Mode.SignIn -> R.string.signin_go; Mode.SignUp -> R.string.signup_go; Mode.Code -> R.string.code_go
            Mode.Forgot -> R.string.forgot_go; Mode.Reset -> R.string.reset_go
        }
        BigButton(stringResource(go), ::submit, enabled = !busy && ready())
        if (mode == Mode.SignIn) androidx.compose.material3.TextButton(onClick = { error = null; mode = Mode.Forgot }, enabled = !busy,
            modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.forgot_link), color = AndaazColors.Sub) }
        val other = when (mode) {
            Mode.SignIn -> R.string.signup_link; Mode.SignUp -> R.string.signin_link; Mode.Code -> R.string.code_resend
            Mode.Forgot, Mode.Reset -> R.string.signin_link
        }
        androidx.compose.material3.TextButton(onClick = {
            error = null
            when (mode) {
                Mode.SignIn -> mode = Mode.SignUp
                Mode.SignUp, Mode.Forgot, Mode.Reset -> mode = Mode.SignIn
                Mode.Code -> scope.launch {
                    val r = withContext(Dispatchers.IO) { auth.resendCode(email) }
                    error = if (r == null) context.getString(R.string.code_sent) else authError(r)?.let { context.getString(it) } ?: offline
                }
            }
        }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text(stringResource(other), color = AndaazColors.Sub) }
    }
}

private enum class Mode { SignIn, SignUp, Code, Forgot, Reset }

/** A clear message for a Cognito error type during sign-in or sign-up; null = use the generic one. */
fun authError(type: String): Int? = when (type) {
    "UsernameExistsException" -> R.string.err_exists
    "InvalidPasswordException" -> R.string.err_password
    "CodeMismatchException" -> R.string.err_code
    "ExpiredCodeException" -> R.string.err_code_expired
    "InvalidParameterException" -> R.string.err_email
    "LimitExceededException", "TooManyRequestsException", "TooManyFailedAttemptsException" -> R.string.err_limit
    else -> null
}
