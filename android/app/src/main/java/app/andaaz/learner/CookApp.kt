package app.andaaz.learner

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.res.stringResource
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import app.andaaz.R
import androidx.compose.runtime.DisposableEffect
import app.andaaz.data.AndaazRepository
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.ui.components.BackBar
import app.andaaz.ui.components.PermissionGate
import app.andaaz.voice.rememberSpeaker
import app.andaaz.voice.rememberVoiceInput

/** The learner's side: family recipes → classic recipe → get ready → live → done (docs/learner-ux.md §2). */
@Composable
fun CookApp(repository: AndaazRepository, onSwitch: () -> Unit, openRecipe: String? = null, onOpened: () -> Unit = {}, onProfile: () -> Unit = {}) {
    val nav = rememberNavController()
    // A shared link was just accepted: show that recipe (it is already in the list: accept() synced).
    LaunchedEffect(openRecipe) { if (openRecipe != null) { nav.navigate("recipe/$openRecipe"); onOpened() } }
    val speaker = rememberSpeaker()
    val voice = rememberVoiceInput()
    val recipes by repository.recipes.collectAsState()
    // The recipe at the servings the learner picked, carried from classic into live.
    var cooking by remember { mutableStateOf<Recipe?>(null) }
    var cookedMs by remember { mutableLongStateOf(0L) }

    NavHost(nav, startDestination = "list") {
        composable("list") {
            FamilyRecipesScreen(recipes.filter { it.status != RecipeStatus.Processing }, onOpen = { nav.navigate("recipe/${it.id}") }, onSwitch = onSwitch, onProfile = onProfile)
        }
        composable("recipe/{id}") { entry -> BackBar(onBack = { nav.popBackStack() }) {
            val recipe = recipes.firstOrNull { it.id == entry.arguments?.getString("id") } ?: return@BackBar
            val context = androidx.compose.ui.platform.LocalContext.current
            ClassicRecipeScreen(recipe, repository, onCook = {
                // Live mode walks the steps: with none yet there is nothing to cook along to.
                if (it.steps.isEmpty()) android.widget.Toast.makeText(context, R.string.no_steps_yet, android.widget.Toast.LENGTH_LONG).show()
                else { cooking = it; nav.navigate("ready") }
            })
        } }
        composable("ready") { BackBar(onBack = { nav.popBackStack() }) {
            val r = cooking ?: return@BackBar
            KeepScreenOn()
            PermissionGate(stringResource(R.string.permission_learner)) {
                GetReadyScreen(r, speaker, onStart = { nav.navigate("live") })
            }
        } }
        composable("live") {
            val r = cooking ?: return@composable
            KeepScreenOn()
            LiveCookScreen(r, speaker, voice, stepVoice = { repository.voiceLines(r.id, r.servings) }, idToken = repository::idToken, onFinished = { ms ->
                cookedMs = ms
                nav.navigate("done") { popUpTo("recipe/{id}") }
            })
        }
        composable("done") { BackBar(onBack = { nav.popBackStack() }) {
            val r = cooking ?: return@BackBar
            DoneScreen(r, cookedMs, onBack = { nav.popBackStack("list", inclusive = false) })
        } }
    }
}

/** Hands are in the dough: the screen must not sleep while she gets ready or cooks along. */
@Composable
private fun KeepScreenOn() {
    val view = androidx.compose.ui.platform.LocalView.current
    // Get Ready and live share one window, and the next screen starts before the last one ends: count the holders.
    DisposableEffect(view) {
        screenOnHolders++
        view.keepScreenOn = true
        onDispose { if (--screenOnHolders == 0) view.keepScreenOn = false }
    }
}

private var screenOnHolders = 0 // main thread only
