package app.andaaz.ui.screens

import android.Manifest
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Logout
import androidx.compose.material.icons.filled.AccountCircle
import androidx.compose.material.icons.filled.PhotoCamera
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import app.andaaz.R
import app.andaaz.data.Auth
import app.andaaz.data.claim
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.Pill
import app.andaaz.ui.components.TextAction
import app.andaaz.ui.theme.AndaazColors
import coil.compose.AsyncImage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** The signed-in account's photo on this phone; [stamp] changes whenever the picture does, so it reloads. */
object AccountPhoto {
    var file by mutableStateOf<File?>(null)
    var stamp by mutableLongStateOf(0L)

    /** Point at [sub]'s photo (called on sign-in and after a change). */
    fun use(context: Context, sub: String?) {
        file = sub?.let { photoFile(context, it) }?.takeIf { it.exists() }
        stamp = file?.lastModified() ?: 0L
    }
}

private fun photoFile(context: Context, sub: String) = File(context.filesDir, "profile/$sub.jpg")

/** Round picture of the account: the photo, else the name's first letter, else a person icon. */
@Composable
fun Avatar(name: String, size: Dp, modifier: Modifier = Modifier) {
    Box(modifier.size(size).clip(CircleShape).background(AndaazColors.Chip), contentAlignment = Alignment.Center) {
        val photo = AccountPhoto.file
        when {
            photo != null -> key(AccountPhoto.stamp) {
                AsyncImage(model = photo, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            }
            name.isNotBlank() -> Text(name.trim().take(1).uppercase(), color = AndaazColors.Accent,
                style = MaterialTheme.typography.headlineMedium.copy(fontSize = (size.value * 0.42f).sp, fontWeight = FontWeight.SemiBold))
            else -> Icon(Icons.Filled.AccountCircle, null, tint = AndaazColors.Accent, modifier = Modifier.fillMaxSize())
        }
    }
}

/** Edit the account: photo (camera or gallery), full name, phone, password; sign out. */
@Composable
fun ProfileScreen(auth: Auth, onSignOut: () -> Unit, onClose: () -> Unit) {
    BackHandler(onBack = onClose)
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val token = remember { auth.storedToken() }
    val sub = remember { claim(token, "sub") ?: "me" }
    var name by remember { mutableStateOf(claim(token, "name").orEmpty()) }
    var email by remember { mutableStateOf(claim(token, "email").orEmpty()) }
    var phone by remember { mutableStateOf("") }
    var savedName by remember { mutableStateOf(name) }
    var savedPhone by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    var changing by remember { mutableStateOf(false) }
    var oldPassword by remember { mutableStateOf("") }
    var newPassword by remember { mutableStateOf("") }
    var passwordMessage by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        AccountPhoto.use(context, sub)
        withContext(Dispatchers.IO) { auth.profile() }?.let {
            if (it.name.isNotBlank()) { name = it.name; savedName = it.name }
            if (it.email.isNotBlank()) email = it.email
            phone = it.phone; savedPhone = it.phone
        }
        if (name.isBlank()) name = email.substringBefore('@')
    }

    fun setPhoto(bitmap: Bitmap?) {
        if (bitmap == null) return
        val file = photoFile(context, sub).apply { parentFile?.mkdirs() }
        file.outputStream().use { squareCrop(bitmap, 512).compress(Bitmap.CompressFormat.JPEG, 88, it) }
        AccountPhoto.use(context, sub)
    }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) scope.launch { setPhoto(withContext(Dispatchers.IO) { decode(context, uri) }) }
    }
    val shot = remember { File(context.cacheDir, "camera/profile.jpg") }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        if (result.resultCode == android.app.Activity.RESULT_OK && shot.exists()) {
            scope.launch { setPhoto(withContext(Dispatchers.IO) { decode(context, Uri.fromFile(shot)) }) }
        }
    }
    fun openCamera() {
        shot.parentFile?.mkdirs()
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", shot)
        val intent = Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, uri)
            .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
            // A selfie: most camera apps open on the front camera with these.
            .putExtra("android.intent.extras.CAMERA_FACING", 1)
            .putExtra("android.intent.extras.LENS_FACING_FRONT", 1)
            .putExtra("android.intent.extra.USE_FRONT_CAMERA", true)
        runCatching { camera.launch(intent) }
    }
    val cameraPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) openCamera() }

    val colors = OutlinedTextFieldDefaults.colors(
        focusedTextColor = AndaazColors.Text, unfocusedTextColor = AndaazColors.Text, disabledTextColor = AndaazColors.Sub,
        focusedBorderColor = AndaazColors.Accent, unfocusedBorderColor = AndaazColors.Sub, disabledBorderColor = AndaazColors.Line,
        focusedLabelColor = AndaazColors.Accent, unfocusedLabelColor = AndaazColors.Sub, disabledLabelColor = AndaazColors.Sub,
        cursorColor = AndaazColors.Accent, focusedSupportingTextColor = AndaazColors.Sub, unfocusedSupportingTextColor = AndaazColors.Sub,
        disabledSupportingTextColor = AndaazColors.Sub,
    )
    val offline = stringResource(R.string.signin_offline)
    val dirty = name.trim() != savedName.trim() || normalizePhone(phone) != normalizePhone(savedPhone)

    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).imePadding().verticalScroll(rememberScrollState())
        .padding(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 28.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose, modifier = Modifier.size(48.dp)) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.profile_close), tint = AndaazColors.Text)
            }
            Spacer(Modifier.width(4.dp))
            Text(stringResource(R.string.profile_screen_title), color = AndaazColors.Text,
                style = MaterialTheme.typography.headlineMedium.copy(fontWeight = FontWeight.SemiBold))
        }
        Spacer(Modifier.height(20.dp))
        Avatar(name, 128.dp, Modifier.align(Alignment.CenterHorizontally).border(3.dp, AndaazColors.Surf, CircleShape))
        Spacer(Modifier.height(16.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Pill(stringResource(R.string.profile_take_photo), onClick = { cameraPermission.launch(Manifest.permission.CAMERA) },
                modifier = Modifier.weight(1f), icon = Icons.Filled.PhotoCamera, filled = false, height = 48.dp)
            Pill(stringResource(R.string.profile_choose_photo), onClick = {
                gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            }, modifier = Modifier.weight(1f), icon = Icons.Filled.PhotoLibrary, filled = false, height = 48.dp)
        }
        if (AccountPhoto.file != null) {
            TextAction(stringResource(R.string.profile_remove_photo), {
                photoFile(context, sub).delete(); AccountPhoto.use(context, sub)
            }, Modifier.align(Alignment.CenterHorizontally))
        }
        Text(stringResource(R.string.profile_photo_note), color = AndaazColors.Sub, style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.align(Alignment.CenterHorizontally).padding(top = 6.dp))

        Spacer(Modifier.height(22.dp))
        OutlinedTextField(name, { name = it.take(60); message = null }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
            label = { Text(stringResource(R.string.profile_name)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text, imeAction = ImeAction.Next))
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(email, {}, Modifier.fillMaxWidth(), singleLine = true, colors = colors, enabled = false,
            label = { Text(stringResource(R.string.signin_email)) },
            supportingText = { Text(stringResource(R.string.profile_email_note)) })
        Spacer(Modifier.height(4.dp))
        OutlinedTextField(phone, { phone = it.filter { c -> c.isDigit() || c in "+ -" }.take(20); message = null }, Modifier.fillMaxWidth(),
            singleLine = true, colors = colors, label = { Text(stringResource(R.string.profile_phone)) },
            supportingText = { Text(stringResource(R.string.profile_phone_hint)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone, imeAction = ImeAction.Done))
        message?.let { Text(it, color = if (failed) AndaazColors.Rec else AndaazColors.Ok, style = MaterialTheme.typography.bodyLarge,
            modifier = Modifier.padding(top = 6.dp)) }
        Spacer(Modifier.height(12.dp))
        BigButton(stringResource(R.string.profile_save), {
            val cleanPhone = normalizePhone(phone)
            when {
                name.isBlank() -> { failed = true; message = context.getString(R.string.profile_err_name) }
                cleanPhone == null -> { failed = true; message = context.getString(R.string.profile_err_phone) }
                else -> {
                    busy = true; message = null
                    scope.launch {
                        val error = withContext(Dispatchers.IO) { auth.updateProfile(name.trim(), cleanPhone) }
                        busy = false
                        failed = error != null
                        message = when (error) {
                            null -> { savedName = name.trim(); savedPhone = cleanPhone; phone = cleanPhone; context.getString(R.string.profile_saved) }
                            "offline" -> offline
                            "InvalidParameterException" -> context.getString(R.string.profile_err_phone)
                            else -> authError(error)?.let { context.getString(it) } ?: offline
                        }
                    }
                }
            }
        }, enabled = !busy && dirty)

        Spacer(Modifier.height(22.dp))
        HorizontalDivider(color = AndaazColors.Line)
        Spacer(Modifier.height(10.dp))
        if (!changing) {
            TextAction(stringResource(R.string.profile_password), { changing = true; passwordMessage = null })
        } else {
            Text(stringResource(R.string.profile_password), color = AndaazColors.Text, style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.padding(vertical = 8.dp))
            OutlinedTextField(oldPassword, { oldPassword = it }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
                label = { Text(stringResource(R.string.profile_current_password)) }, visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Next))
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(newPassword, { newPassword = it }, Modifier.fillMaxWidth(), singleLine = true, colors = colors,
                label = { Text(stringResource(R.string.profile_new_password)) }, visualTransformation = PasswordVisualTransformation(),
                supportingText = { Text(stringResource(R.string.signup_rule)) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done))
            passwordMessage?.let { Text(it, color = AndaazColors.Sub, style = MaterialTheme.typography.bodyLarge) }
            Spacer(Modifier.height(8.dp))
            Pill(stringResource(R.string.profile_password), onClick = {
                if (!busy && oldPassword.isNotEmpty() && newPassword.isNotEmpty()) {
                    busy = true
                    scope.launch {
                        val error = withContext(Dispatchers.IO) { auth.changePassword(oldPassword, newPassword) }
                        busy = false
                        passwordMessage = when (error) {
                            null -> { oldPassword = ""; newPassword = ""; changing = false; context.getString(R.string.profile_password_changed) }
                            "NotAuthorizedException" -> context.getString(R.string.profile_err_current)
                            "offline" -> offline
                            else -> authError(error)?.let { context.getString(it) } ?: offline
                        }
                    }
                }
            }, modifier = Modifier.fillMaxWidth(), filled = false, height = 48.dp)
        }
        if (!changing) passwordMessage?.let { Text(it, color = AndaazColors.Ok, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(start = 20.dp)) }
        Spacer(Modifier.height(10.dp))
        HorizontalDivider(color = AndaazColors.Line)
        Spacer(Modifier.height(18.dp))
        Pill(stringResource(R.string.sign_out), onClick = onSignOut, modifier = Modifier.fillMaxWidth(),
            icon = Icons.AutoMirrored.Filled.Logout, filled = false, height = 52.dp)
    }
}

/** "+91 98765-43210" -> "+919876543210"; ten digits alone are taken as an Indian number; "" stays ""; null = not a number. */
internal fun normalizePhone(raw: String): String? {
    val digits = raw.filter(Char::isDigit)
    if (digits.isEmpty()) return ""
    val full = when {
        raw.trim().startsWith("+") -> digits
        digits.length == 10 -> "91$digits"
        digits.length == 11 && digits.startsWith("0") -> "91${digits.drop(1)}"
        else -> digits
    }
    return if (full.length in 8..15) "+$full" else null
}

/** The picture at [uri], upright (EXIF applied on Android 9+) and at most about 1024 px, or null. */
private fun decode(context: Context, uri: Uri): Bitmap? = runCatching {
    if (Build.VERSION.SDK_INT >= 28) {
        ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver, uri)) { decoder, info, _ ->
            val longest = maxOf(info.size.width, info.size.height)
            if (longest > 1024) decoder.setTargetSampleSize(longest / 1024)
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        }
    } else {
        context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = 4 }) }
    }
}.getOrNull()

private fun squareCrop(bitmap: Bitmap, size: Int): Bitmap {
    val side = minOf(bitmap.width, bitmap.height)
    val square = Bitmap.createBitmap(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side)
    return Bitmap.createScaledBitmap(square, size, size, true)
}
