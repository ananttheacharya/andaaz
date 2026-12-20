package app.andaaz.learner

import app.andaaz.ui.components.Steam
import app.andaaz.ui.components.rajai
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.platform.LocalContext
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.mutableFloatStateOf
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.common.Player
import androidx.media3.common.MediaItem
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.Headphones
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.capture.rememberLevel
import app.andaaz.data.AndaazRepository
import app.andaaz.data.Recipe
import app.andaaz.data.Step
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.Chip
import app.andaaz.ui.components.ClipDialog
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.QuietButton
import app.andaaz.ui.components.TextAction
import app.andaaz.ui.screens.LevelGuide
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import kotlinx.coroutines.delay

@Composable
fun FamilyRecipesScreen(recipes: List<Recipe>, onOpen: (Recipe) -> Unit, onSwitch: () -> Unit) {
    Column(Modifier.fillMaxSize().rajai().padding(horizontal = 22.dp, vertical = 20.dp)) {
        Text(stringResource(R.string.learner_title), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
        Text(stringResource(R.string.learner_sub), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
        Spacer(Modifier.height(12.dp))
        if (recipes.isEmpty()) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(stringResource(R.string.learner_empty), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub, textAlign = TextAlign.Center)
            }
        } else LazyColumn(Modifier.weight(1f)) {
            items(recipes, key = { it.id }) { r ->
                Row(Modifier.fillMaxWidth().clickable { onOpen(r) }.padding(vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                    FramePicture(r.finalPhoto, Modifier.size(62.dp), corner = 14.dp)
                    Spacer(Modifier.width(16.dp))
                    Column {
                        Text(r.titleNative ?: r.title, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text)
                        Text(pluralStringResource(R.plurals.learner_steps, r.steps.size, r.steps.size), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
                    }
                }
                HorizontalDivider(color = AndaazColors.Line)
            }
        }
        TextAction(stringResource(R.string.switch_to_record), onSwitch, Modifier.align(Alignment.CenterHorizontally))
    }
}

/** Classic mode: servings changer, amounts in ml/g and in mom's words, steps with mom's clips. */
@Composable
fun ClassicRecipeScreen(base: Recipe, repository: AndaazRepository, onCook: (Recipe) -> Unit) {
    val baseServings = base.servings ?: 2
    var servings by rememberSaveable { mutableIntStateOf(baseServings) }
    var recipe by remember { mutableStateOf(base) }
    var offline by remember { mutableStateOf(false) }
    var clip by remember { mutableStateOf<Step?>(null) }
    var watchAll by remember { mutableStateOf(false) }
    var listen by remember { mutableStateOf(false) }
    LaunchedEffect(servings, base) {
        if (servings == baseServings) { recipe = base; offline = false; return@LaunchedEffect }
        delay(300) // let quick taps settle before asking the server
        val scaled = repository.scaled(base.id, servings)
        offline = scaled == null
        recipe = scaled ?: base
    }

    Column(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(horizontal = 22.dp, vertical = 16.dp)) {
            item {
                FramePicture(recipe.finalPhoto, Modifier.fillMaxWidth().height(200.dp), corner = 24.dp)
                Spacer(Modifier.height(18.dp))
                Text(recipe.titleNative ?: recipe.title, style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
                Text("${stringResource(R.string.learner_title)} · ${pluralStringResource(R.plurals.learner_steps, recipe.steps.size, recipe.steps.size)}",
                    style = MaterialTheme.typography.titleMedium, color = AndaazColors.Sub)
                recipe.video?.let {
                    // Her own recording, kept beside the recipe: the whole video, or just her voice.
                    Spacer(Modifier.height(16.dp))
                    Text(stringResource(R.string.moms_recording), style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
                    Spacer(Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        QuietButton(stringResource(R.string.watch_video), onClick = { listen = false; watchAll = true },
                            modifier = Modifier.weight(1f), icon = Icons.Filled.PlayArrow)
                        QuietButton(stringResource(R.string.listen), onClick = { listen = true },
                            modifier = Modifier.weight(1f), icon = Icons.Filled.Headphones)
                    }
                }
                Spacer(Modifier.height(18.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.servings), style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text, modifier = Modifier.weight(1f))
                    RoundIcon(Icons.Filled.Remove, stringResource(R.string.fewer_servings), enabled = servings > 1) { servings-- }
                    Text("$servings", style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text,
                        textAlign = TextAlign.Center, modifier = Modifier.width(56.dp))
                    RoundIcon(Icons.Filled.Add, stringResource(R.string.more_servings), enabled = servings < 20) { servings++ }
                }
                if (offline) { Spacer(Modifier.height(8.dp)); Chip(stringResource(R.string.offline_amounts, baseServings)) }
                SectionTitle(stringResource(R.string.ingredients))
            }
            items(recipe.ingredients, key = { it.id }) { ing ->
                Row(Modifier.fillMaxWidth().padding(vertical = 12.dp)) {
                    Text(ing.amount.orEmpty(), style = MaterialTheme.typography.titleMedium, color = AndaazColors.Accent, modifier = Modifier.width(100.dp))
                    Column {
                        Text(ing.name, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text)
                        ing.saidAs?.let { Text(stringResource(R.string.mom_said, it), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub) }
                    }
                }
                HorizontalDivider(color = AndaazColors.Line)
            }
            item { SectionTitle(stringResource(R.string.steps)) }
            itemsIndexed(recipe.steps, key = { _, s -> s.id }) { i, step ->
                Row(Modifier.fillMaxWidth().padding(vertical = 14.dp)) {
                    Text("${i + 1}", style = MaterialTheme.typography.titleLarge, color = AndaazColors.Accent, modifier = Modifier.width(36.dp))
                    Column {
                        Text(step.instruction, style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Text)
                        step.momQuote?.let {
                            Spacer(Modifier.height(4.dp))
                            Text(stringResource(R.string.mom_said, it), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
                        }
                        val meta = listOfNotNull(step.expectedS?.let(::approx), step.heat?.takeIf { it in setOf("low", "medium", "high") }?.let { stringResource(R.string.flame, it.replaceFirstChar(Char::uppercase)) })
                        if (meta.isNotEmpty() || (recipe.video != null && step.startS != null)) {
                            Spacer(Modifier.height(8.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                                meta.forEach { Chip(it) }
                                if (recipe.video != null && step.startS != null) {
                                    QuietButton(stringResource(R.string.moms_clip), onClick = { clip = step }, icon = Icons.Filled.PlayArrow)
                                }
                            }
                        }
                    }
                }
                HorizontalDivider(color = AndaazColors.Line)
            }
        }
        if (listen && recipe.video != null) ListenBar(recipe.video!!, onClose = { listen = false })
        Box(Modifier.padding(horizontal = 22.dp, vertical = 14.dp)) {
            BigButton(stringResource(R.string.cook_live), onClick = { listen = false; onCook(recipe) }, icon = Icons.Filled.Videocam)
        }
    }
    clip?.let { s ->
        ClipDialog(recipe.video!!, onClose = { clip = null }, startMs = (s.startS!! * 1000).toLong(), endMs = s.endS?.let { (it * 1000).toLong() })
    }
    if (watchAll) ClipDialog(recipe.video!!, onClose = { watchAll = false }, controls = true)
}

/** Mom's voice from her recording, sound only: play or pause, how far along, close. */
@Composable
private fun ListenBar(url: String, onClose: () -> Unit) {
    val context = LocalContext.current
    val player = remember {
        ExoPlayer.Builder(context).build().apply { setMediaItem(MediaItem.fromUri(url)); prepare(); playWhenReady = true }
    }
    var playing by remember { mutableStateOf(true) }
    var progress by remember { mutableFloatStateOf(0f) }
    DisposableEffect(Unit) { onDispose { player.release() } }
    LaunchedEffect(Unit) {
        while (true) {
            val d = player.duration
            progress = if (d > 0) (player.currentPosition.toFloat() / d).coerceIn(0f, 1f) else 0f
            playing = player.isPlaying || (player.playWhenReady && player.playbackState == Player.STATE_BUFFERING)
            if (player.playbackState == Player.STATE_ENDED) { onClose(); break }
            delay(250)
        }
    }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 22.dp).clip(RoundedCornerShape(20.dp)).background(AndaazColors.Surf)
            .padding(horizontal = 10.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RoundIcon(if (playing) Icons.Filled.Pause else Icons.Filled.PlayArrow,
            stringResource(if (playing) R.string.pause else R.string.resume)) { player.playWhenReady = !player.playWhenReady }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.listen_to_mom), style = MaterialTheme.typography.labelMedium, color = AndaazColors.Text)
            Spacer(Modifier.height(6.dp))
            LinearProgressIndicator(progress = { progress }, modifier = Modifier.fillMaxWidth().height(4.dp).clip(CircleShape),
                color = AndaazColors.Accent, trackColor = AndaazColors.Line, drawStopIndicator = {})
        }
        Spacer(Modifier.width(12.dp))
        RoundIcon(Icons.Filled.Close, stringResource(R.string.close), onClick = onClose)
    }
}

/** Set up and ingredients check in one screen; Start always works (the level is a guide). */
@Composable
fun GetReadyScreen(recipe: Recipe, speaker: Speaker, onStart: () -> Unit) {
    val title = stringResource(R.string.get_ready)
    val body = stringResource(R.string.get_ready_body)
    LaunchedEffect(Unit) { speaker.speak("$title. $body") }
    Column(Modifier.fillMaxSize()) {
        Column(Modifier.weight(1f).padding(horizontal = 22.dp, vertical = 16.dp)) {
            Text(title, style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
            Spacer(Modifier.height(6.dp))
            Text(body, style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub)
            Spacer(Modifier.height(28.dp))
            val level by rememberLevel()
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { LevelGuide(level) }
            Spacer(Modifier.height(28.dp))
            // No up-front checklist: each step shows the ingredients it uses when it comes up (live mode).
            Text(pluralStringResource(R.plurals.learner_steps, recipe.steps.size, recipe.steps.size) +
                " · " + stringResource(R.string.ingredients_as_you_go),
                style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text)
        }
        Box(Modifier.padding(horizontal = 22.dp, vertical = 14.dp)) {
            BigButton(stringResource(R.string.start_cooking), onClick = { speaker.stop(); onStart() })
        }
    }
}

@Composable
fun DoneScreen(recipe: Recipe, cookedMs: Long, onBack: () -> Unit) {
    Column(Modifier.fillMaxSize().rajai().padding(horizontal = 24.dp, vertical = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Spacer(Modifier.weight(1f))
        Steam(Modifier.size(140.dp, 80.dp))
        FramePicture(recipe.finalPhoto, Modifier.size(220.dp), corner = 110.dp)
        Spacer(Modifier.height(28.dp))
        Text(stringResource(R.string.well_done), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
        Spacer(Modifier.height(8.dp))
        Text(stringResource(R.string.cooked_in, approx(cookedMs / 1000.0).removePrefix("~")), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub)
        Spacer(Modifier.weight(1f))
        BigButton(stringResource(R.string.back_to_recipes), onClick = onBack)
    }
}

@Composable
internal fun RoundIcon(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, enabled: Boolean = true, size: androidx.compose.ui.unit.Dp = 48.dp,
                       container: androidx.compose.ui.graphics.Color = AndaazColors.Surf, tint: androidx.compose.ui.graphics.Color = AndaazColors.Text, onClick: () -> Unit) {
    Box(
        Modifier.size(size).clip(CircleShape).background(container).clickable(enabled = enabled, onClick = onClick).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (enabled) tint else AndaazColors.Idle, modifier = Modifier.size(size * 0.5f)) }
}

@Composable
private fun SectionTitle(text: String) {
    Text(text, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text, modifier = Modifier.padding(top = 28.dp, bottom = 4.dp))
}

/** "~20 s", "~4 min". */
internal fun approx(seconds: Double): String =
    if (seconds < 60) "~${(Math.round(seconds / 5.0) * 5).coerceAtLeast(5)} s" else "~${Math.round(seconds / 60.0)} min"
