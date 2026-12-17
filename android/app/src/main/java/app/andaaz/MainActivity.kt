package app.andaaz

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import app.andaaz.capture.DemoLiveQuestions
import app.andaaz.data.AndaazRepository
import app.andaaz.data.CaptureDraft
import app.andaaz.data.FakeRepository
import app.andaaz.data.Prefs
import app.andaaz.data.RecipeStatus
import app.andaaz.ui.components.PermissionGate
import app.andaaz.ui.screens.FinishScreen
import app.andaaz.ui.screens.FollowUpScreen
import app.andaaz.ui.screens.HeadsUpScreen
import app.andaaz.ui.screens.HomeScreen
import app.andaaz.ui.screens.RecipeCardScreen
import app.andaaz.ui.screens.RecordScreen
import app.andaaz.ui.theme.AndaazTheme
import app.andaaz.voice.rememberSpeaker
import app.andaaz.voice.rememberVoiceInput
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    // Swap for the REST-backed repository once the API exists.
    private val repository: AndaazRepository by lazy { FakeRepository() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            AndaazTheme {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) { MomApp(repository) }
            }
        }
    }
}

private object Routes {
    const val HOME = "home"
    const val HEADS_UP = "heads_up"
    const val RECORD = "record"
    const val FINISH = "finish"
    const val QUESTIONS = "questions/{id}"
    const val RECIPE = "recipe/{id}"
    fun questions(id: String) = "questions/$id"
    fun recipe(id: String) = "recipe/$id"
}

/** Mom's side: Home → Heads-up → Record → Finish (dish, servings, photo) → Saved; later Questions → Recipe card. */
@Composable
fun MomApp(repository: AndaazRepository) {
    val nav = rememberNavController()
    val context = LocalContext.current
    val prefs = remember { Prefs(context) }
    val speaker = rememberSpeaker()
    val voice = rememberVoiceInput()
    val scope = rememberCoroutineScope()
    val recipes by repository.recipes.collectAsState()
    // Holds the capture across the record → finish screens.
    val draft = remember { arrayOf(CaptureDraft()) }
    val phoneMoved = if (java.util.Locale.getDefault().language == "hi") "फ़ोन हिल गया है, सीधा कर दीजिए" else "The phone moved. Please straighten it."

    NavHost(nav, startDestination = Routes.HOME) {
        composable(Routes.HOME) {
            HomeScreen(
                recipes = recipes,
                onRecord = { draft[0] = CaptureDraft(); nav.navigate(Routes.HEADS_UP) },
                onOpen = { r ->
                    nav.navigate(if (r.status == RecipeStatus.NeedsAnswers) Routes.questions(r.id) else Routes.recipe(r.id))
                },
            )
        }
        composable(Routes.HEADS_UP) {
            PermissionGate {
                HeadsUpScreen(speaker, canSkip = prefs.canSkipTips, onStart = {
                    nav.navigate(Routes.RECORD) { popUpTo(Routes.HOME) }
                })
            }
        }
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
        composable(Routes.FINISH) {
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
        }
        composable(Routes.QUESTIONS) { entry ->
            val id = entry.arguments?.getString("id").orEmpty()
            val recipe = repository.recipe(id)
            FollowUpScreen(
                questions = remember(id) { recipe?.openQuestions.orEmpty() },
                speaker = speaker, voice = voice,
                onAnswer = { qid, text, option -> scope.launch { repository.answer(id, qid, text, option) } },
                onFinished = { nav.navigate(Routes.recipe(id)) { popUpTo(Routes.HOME) } },
            )
        }
        composable(Routes.RECIPE) { entry ->
            val id = entry.arguments?.getString("id").orEmpty()
            val recipe = recipes.firstOrNull { it.id == id }
            if (recipe != null) {
                RecipeCardScreen(recipe, speaker, voice, onReportProblem = { scope.launch { repository.reportProblem(id, it) } })
            }
        }
    }
}
