package app.andaaz.learner

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import app.andaaz.BuildConfig
import app.andaaz.R
import app.andaaz.data.HttpRepository
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.ui.components.PermissionGate
import app.andaaz.ui.theme.AndaazTheme
import app.andaaz.voice.rememberSpeaker
import app.andaaz.voice.rememberVoiceInput

/** The learner's app: family recipes → classic recipe → get ready → live → done (docs/learner-ux.md §2). */
class LearnerActivity : ComponentActivity() {
    // shortcut: no uploads on this side, so a second client is safe; share one with MainActivity if it ever writes.
    private val repository by lazy { HttpRepository(BuildConfig.API_BASE_URL, java.io.File(filesDir, "learner")) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Dark theme on any system setting: light status-bar icons.
        enableEdgeToEdge(SystemBarStyle.dark(android.graphics.Color.TRANSPARENT), SystemBarStyle.dark(android.graphics.Color.TRANSPARENT))
        setContent {
            AndaazTheme {
                Surface(Modifier.fillMaxSize().safeDrawingPadding()) { CookApp(repository) }
            }
        }
    }
}

@Composable
private fun CookApp(repository: HttpRepository) {
    val nav = rememberNavController()
    val speaker = rememberSpeaker()
    val voice = rememberVoiceInput()
    val recipes by repository.recipes.collectAsState()
    // The recipe at the servings the learner picked, carried from classic into live.
    var cooking by remember { mutableStateOf<Recipe?>(null) }
    var cookedMs by remember { mutableLongStateOf(0L) }

    NavHost(nav, startDestination = "list") {
        composable("list") {
            FamilyRecipesScreen(recipes.filter { it.status != RecipeStatus.Processing }, onOpen = { nav.navigate("recipe/${it.id}") })
        }
        composable("recipe/{id}") { entry ->
            val recipe = recipes.firstOrNull { it.id == entry.arguments?.getString("id") } ?: return@composable
            ClassicRecipeScreen(recipe, repository, onCook = { cooking = it; nav.navigate("ready") })
        }
        composable("ready") {
            val r = cooking ?: return@composable
            PermissionGate(stringResource(R.string.permission_learner)) {
                GetReadyScreen(r, speaker, onStart = { nav.navigate("live") })
            }
        }
        composable("live") {
            val r = cooking ?: return@composable
            LiveCookScreen(r, speaker, voice, onFinished = { ms ->
                cookedMs = ms
                nav.navigate("done") { popUpTo("recipe/{id}") }
            })
        }
        composable("done") {
            val r = cooking ?: return@composable
            DoneScreen(r, cookedMs, onBack = { nav.popBackStack("list", inclusive = false) })
        }
    }
}
