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
    val wrong = stringResource(R.string.signin_wrong)
    val offline = stringResource(R.string.signin_offline)
    val colors = OutlinedTextFieldDefaults.colors(
        focusedTextColor = AndaazColors.Text, unfocusedTextColor = AndaazColors.Text,
        focusedBorderColor = AndaazColors.Accent, unfocusedBorderColor = AndaazColors.Sub,
        focusedLabelColor = AndaazColors.Accent, unfocusedLabelColor = AndaazColors.Sub, cursorColor = AndaazColors.Accent,
    )
    fun submit() {
        if (busy || email.isBlank() || password.isBlank()) return
        busy = true; error = null
        scope.launch {
            val reason = withContext(Dispatchers.IO) { auth.signIn(email, password) }
            busy = false
            error = when (reason) { null -> null; "offline" -> offline; else -> wrong }
        }
    }

    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).imePadding().padding(horizontal = 24.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Logo()
        HeroArt(Modifier.fillMaxWidth().weight(1f, fill = false).heightIn(max = 260.dp))
        Spacer(Modifier.weight(1f))
        Text(stringResource(R.string.signin_sub), color = AndaazColors.Text,
            style = MaterialTheme.typography.headlineMedium.copy(fontWeight = FontWeight.SemiBold))
        Spacer(Modifier.height(4.dp))
        OutlinedTextField(email, { email = it }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
            label = { Text(stringResource(R.string.signin_email)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email, imeAction = ImeAction.Next))
        OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
            label = { Text(stringResource(R.string.signin_password)) },
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
            keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { submit() }))
        error?.let { Text(it, color = AndaazColors.Rec, style = MaterialTheme.typography.bodyLarge) }
        Spacer(Modifier.weight(1f))
        BigButton(stringResource(R.string.signin_go), ::submit, enabled = !busy && email.isNotBlank() && password.isNotBlank())
    }
}
