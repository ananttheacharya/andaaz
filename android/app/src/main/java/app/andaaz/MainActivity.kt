package app.andaaz

import android.widget.Toast
import androidx.compose.runtime.MutableState
import app.andaaz.data.AcceptResult
import kotlinx.coroutines.delay
import android.content.Intent
import android.net.Uri
import android.content.res.Configuration
import android.os.Bundle
import android.util.Log
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.IntentCompat
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import app.andaaz.capture.DemoLiveQuestions
import app.andaaz.data.AndaazRepository
import app.andaaz.data.Auth
import app.andaaz.data.CaptureDraft
import app.andaaz.data.HttpRepository
import app.andaaz.data.Prefs
import app.andaaz.data.RecipeStatus
import app.andaaz.ui.components.BackBar
import app.andaaz.ui.components.PermissionGate
import app.andaaz.ui.screens.FinishScreen
import app.andaaz.ui.screens.FollowUpScreen
import app.andaaz.ui.screens.HeadsUpScreen
import app.andaaz.ui.screens.HomeScreen
import app.andaaz.ui.screens.LinkScreen
import app.andaaz.ui.screens.WebPageScreen
import app.andaaz.ui.screens.isVideoLink
import app.andaaz.ui.screens.copyVideo
import app.andaaz.ui.screens.findLink
import app.andaaz.ui.screens.RecipeCardScreen
import app.andaaz.ui.screens.RecordScreen
import app.andaaz.ui.screens.SignInScreen
import app.andaaz.ui.screens.WelcomeScreen
import app.andaaz.learner.CookApp
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.ui.theme.AndaazTheme
import app.andaaz.voice.rememberSpeaker
import app.andaaz.voice.rememberVoiceInput
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : ComponentActivity() {
    // One per process: a share opens a second MainActivity, and two uploaders would race on the same capture.
    private val auth: Auth by lazy { sharedAuth ?: Auth(applicationContext, BuildConfig.COGNITO_CLIENT_ID).also { sharedAuth = it } }
    private val repository: AndaazRepository by lazy {
        shared ?: HttpRepository(BuildConfig.API_BASE_URL, applicationContext.filesDir, auth).also { shared = it }
    }

    /** Token of a shared-recipe link the app was opened with; kept until accepted (also across sign-in). */
    private val linkToken = mutableStateOf<String?>(null)

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        shareTokenOf(intent.data?.toString(), BuildConfig.API_BASE_URL)?.let { linkToken.value = it }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) linkToken.value = shareTokenOf(intent?.data?.toString(), BuildConfig.API_BASE_URL)
        // Light or dark follows the phone; AndaazTheme sets the status-bar icons to match (camera screens stay dark).
        AndaazColors.systemDark = (resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
        enableEdgeToEdge()
        setContent {
            AndaazTheme {
                // The bars' strips take the screen's own colour (camera screens are dark, the rest follow the phone).
                Surface(Modifier.fillMaxSize()) {
                    Box(Modifier.fillMaxSize().safeDrawingPadding()) {
                        val signedIn by auth.signedIn.collectAsState()
                        if (signedIn) AndaazApp(repository, intent, linkToken, auth) else SignInScreen(auth)
                    }
                }
            }
        }
    }

    private companion object {
        var shared: AndaazRepository? = null
        var sharedAuth: Auth? = null
    }
}

private object Routes {
    const val HOME = "home"
    const val HEADS_UP = "heads_up"
    const val RECORD = "record"
    const val FINISH = "finish"
    const val LINK = "link"
    const val WEB = "web"
    const val QUESTIONS = "questions/{id}"
    const val RECIPE = "recipe/{id}"
    fun questions(id: String) = "questions/$id"
    fun recipe(id: String) = "recipe/$id"
}

/** One app, two sides: mom records, the learner cooks. The phone remembers its side; a share always means recording. */
@Composable
fun AndaazApp(repository: AndaazRepository, shared: Intent?, linkToken: MutableState<String?> = mutableStateOf(null), auth: Auth? = null) {
    val context = LocalContext.current
    val prefs = remember { Prefs(context) }
    var side by remember { mutableStateOf(if (shared?.action == Intent.ACTION_SEND) Prefs.RECORD else prefs.side) }
    fun pick(s: String) { prefs.side = s; side = s }
    var openRecipe by remember { mutableStateOf<String?>(null) }
    val token = linkToken.value
    LaunchedEffect(token) {
        if (token == null) return@LaunchedEffect
        // Offline or server trouble: keep the token and try again every 15 s while the app is open.
        while (true) {
            val message = when (val r = repository.accept(token)) {
                is AcceptResult.Opened -> { pick(Prefs.COOK); openRecipe = r.recipeId; null }
                AcceptResult.TurnedOff -> R.string.link_turned_off
                AcceptResult.NotFound -> R.string.link_not_found
                AcceptResult.Offline -> {
                    Toast.makeText(context, R.string.link_offline, Toast.LENGTH_SHORT).show()
                    delay(15_000)
                    continue
                }
            }
            message?.let { Toast.makeText(context, it, Toast.LENGTH_LONG).show() }
            linkToken.value = null
            break
        }
    }
    var profile by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { app.andaaz.ui.screens.AccountPhoto.use(context, app.andaaz.data.claim(auth?.storedToken(), "sub")) }
    if (profile && auth != null) {
        app.andaaz.ui.screens.ProfileScreen(auth, onSignOut = {
            profile = false; app.andaaz.ui.screens.AccountPhoto.file = null; repository.signOut()
        }, onClose = { profile = false })
        return
    }
    when (side) {
        null -> WelcomeScreen(::pick)
        Prefs.COOK -> CookApp(repository, onSwitch = { pick(Prefs.RECORD) }, openRecipe = openRecipe, onOpened = { openRecipe = null }, onProfile = { profile = true })
        else -> MomApp(repository, shared, onSwitch = { pick(Prefs.COOK) }, onProfile = { profile = true })
    }
    // Sign-in off (local development): the small dialog is enough.
    if (profile) app.andaaz.ui.components.ProfileDialog(repository.account(), repository.signedIn(), onSignOut = { profile = false; repository.signOut() }, onDismiss = { profile = false })
}

/** Mom's side: Home → Heads-up → Record → Finish (dish, servings, photo) → Saved; later Questions → Recipe card. */
@Composable
fun MomApp(repository: AndaazRepository, shared: Intent?, onSwitch: () -> Unit, onProfile: () -> Unit = {}) {
    val nav = rememberNavController()
    val context = LocalContext.current
    val prefs = remember { Prefs(context) }
    val speaker = rememberSpeaker()
    val voice = rememberVoiceInput()
    val scope = rememberCoroutineScope()
    val recipes by repository.recipes.collectAsState()
    // Holds the capture across the record → finish screens.
    val draft = remember { arrayOf(CaptureDraft()) }
    var linkPrefill by remember { mutableStateOf<String?>(null) }
    var webUrl by remember { mutableStateOf("") }

    fun startFromVideo(uri: Uri) = scope.launch {
        runCatching { withContext(Dispatchers.IO) { copyVideo(context, uri) } }
            .onSuccess { draft[0] = CaptureDraft(video = it); nav.navigate(Routes.FINISH) }
            .onFailure { Log.w("MomApp", "could not read video $uri", it) }
    }
    val pickVideo = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) startFromVideo(uri)
    }
    LaunchedEffect(shared) {
        if (shared?.action != Intent.ACTION_SEND) return@LaunchedEffect
        val stream = IntentCompat.getParcelableExtra(shared, Intent.EXTRA_STREAM, Uri::class.java)
        if (stream != null && shared.type?.startsWith("video/") == true) {
            startFromVideo(stream)
        } else {
            findLink(shared.getStringExtra(Intent.EXTRA_TEXT))?.let { linkPrefill = it; nav.navigate(Routes.LINK) }
        }
    }
    val phoneMoved = if (java.util.Locale.getDefault().language == "hi") "फ़ोन हिल गया है, सीधा कर दीजिए" else "The phone moved. Please straighten it."

    NavHost(nav, startDestination = Routes.HOME) {
        composable(Routes.HOME) {
            HomeScreen(
                recipes = recipes,
                onRecord = { draft[0] = CaptureDraft(); nav.navigate(Routes.HEADS_UP) },
                onChooseVideo = { pickVideo.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.VideoOnly)) },
                onPasteLink = { linkPrefill = null; nav.navigate(Routes.LINK) },
                onOpen = { r ->
                    nav.navigate(if (r.status == RecipeStatus.NeedsAnswers) Routes.questions(r.id) else Routes.recipe(r.id))
                },
                onSwitch = onSwitch,
                onProfile = onProfile,
            )
        }
        composable(Routes.HEADS_UP) { BackBar(onBack = { nav.popBackStack() }) {
            PermissionGate {
                HeadsUpScreen(speaker, canSkip = prefs.canSkipTips, onStart = {
                    nav.navigate(Routes.RECORD) { popUpTo(Routes.HOME) }
                })
            }
        } }
        composable(Routes.RECORD) {
            RecordScreen(
                speaker = speaker,
                liveQuestions = DemoLiveQuestions(),
                phoneMovedNudge = phoneMoved,
                onFinished = { video, prompts ->
                    draft[0] = draft[0].copy(video = video, prompts = prompts)
                    prefs.onRecordingFinished()
                    nav.navigate(Routes.FINISH) { popUpTo(Routes.HOME) }
                },
            )
        }
        composable(Routes.LINK) { BackBar(onBack = { nav.popBackStack() }) {
            LinkScreen(speaker, linkPrefill, onNext = { url ->
                if (isVideoLink(url)) {
                    draft[0] = CaptureDraft(sourceUrl = url)
                    nav.navigate(Routes.FINISH) { popUpTo(Routes.HOME) }
                } else {
                    webUrl = url // a recipe website: she opens it here, the app sends what it shows
                    nav.navigate(Routes.WEB)
                }
            })
        } }
        composable(Routes.WEB) { BackBar(onBack = { nav.popBackStack() }) {
            WebPageScreen(webUrl, onUse = { page, photo, shownUrl ->
                // The page has the dish name, servings and a photo: nothing to ask her, straight home.
                val d = CaptureDraft(sourceUrl = shownUrl, page = page, finalPhoto = photo)
                scope.launch { repository.submitCapture(d) }
                nav.popBackStack(Routes.HOME, inclusive = false)
            })
        } }
        composable(Routes.FINISH) { BackBar(onBack = { nav.popBackStack() }) { PermissionGate {
            FinishScreen(
                speaker = speaker, voice = voice,
                onDish = { draft[0] = draft[0].copy(dishHint = it) },
                onServings = { draft[0] = draft[0].copy(servings = it) },
                onPhoto = { photo ->
                    draft[0] = draft[0].copy(finalPhoto = photo)
                    val d = draft[0]
                    scope.launch { repository.submitCapture(d) }
                },
                onDone = { nav.popBackStack(Routes.HOME, inclusive = false) },
            )
        } } }
        composable(Routes.QUESTIONS) { entry -> BackBar(onBack = { nav.popBackStack() }) {
            val id = entry.arguments?.getString("id").orEmpty()
            val recipe = repository.recipe(id)
            FollowUpScreen(
                questions = remember(id) { recipe?.openQuestions.orEmpty() },
                speaker = speaker, voice = voice,
                voiceLines = { repository.voiceLines(id, null) },
                onAnswer = { qid, text, option -> scope.launch { repository.answer(id, qid, text, option) } },
                onFinished = { nav.navigate(Routes.recipe(id)) { popUpTo(Routes.HOME) } },
            )
        } }
        composable(Routes.RECIPE) { entry -> BackBar(onBack = { nav.popBackStack() }) {
            val id = entry.arguments?.getString("id").orEmpty()
            val recipe = recipes.firstOrNull { it.id == id }
            if (recipe != null) {
                RecipeCardScreen(recipe, speaker, voice, onReportProblem = { scope.launch { repository.reportProblem(id, it) } })
            }
        } }
    }
}

/** The token in a shared-recipe link to our own server (`<api>/r/<token>`), else null. */
fun shareTokenOf(link: String?, apiBase: String): String? {
    val uri = runCatching { java.net.URI(link ?: return null) }.getOrNull() ?: return null
    val api = runCatching { java.net.URI(apiBase) }.getOrNull() ?: return null
    if (!uri.host.equals(api.host, ignoreCase = true) || uri.port != api.port) return null
    return Regex("^/r/([A-Za-z0-9_-]{20,})/?$").find(uri.path ?: return null)?.groupValues?.get(1)
}
