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
import androidx.compose.material.icons.filled.Share
import androidx.compose.runtime.rememberCoroutineScope
import android.content.Intent
import android.widget.Toast
import kotlinx.coroutines.launch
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
import app.andaaz.ui.theme.DarkWhileShown
import app.andaaz.ui.components.card
import app.andaaz.ui.components.Pill
import app.andaaz.ui.components.Eyebrow
import app.andaaz.ui.components.DishPicture
import app.andaaz.ui.components.CircleButton
import androidx.compose.ui.unit.sp
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.graphics.Color
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.automirrored.filled.ArrowForward
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.border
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
fun FamilyRecipesScreen(recipes: List<Recipe>, onOpen: (Recipe) -> Unit, onSwitch: () -> Unit, onProfile: () -> Unit = {}) {
    val featured = recipes.firstOrNull()
    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).verticalScroll(rememberScrollState()).padding(vertical = 20.dp)) {
        Row(Modifier.padding(start = 24.dp, end = 12.dp), verticalAlignment = Alignment.Top) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.learner_sub), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
            Text(
                buildAnnotatedString {
                    append(stringResource(R.string.family_kitchen_a))
                    withStyle(SpanStyle(color = AndaazColors.Accent)) { append(stringResource(R.string.family_kitchen_b)) }
                },
                color = AndaazColors.Text,
                style = MaterialTheme.typography.displaySmall.copy(fontWeight = FontWeight.SemiBold, letterSpacing = (-1).sp),
            )
        }
        app.andaaz.ui.components.ProfileButton(onProfile)
        }
        if (featured == null) {
            Text(stringResource(R.string.learner_empty), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub,
                modifier = Modifier.padding(24.dp))
        } else {
            Featured(featured) { onOpen(featured) }
            if (recipes.size > 1) {
                Text(stringResource(R.string.from_the_family), style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text,
                    modifier = Modifier.padding(start = 24.dp, end = 24.dp, top = 24.dp, bottom = 10.dp))
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    recipes.drop(1).forEach { r ->
                        Column(Modifier.width(164.dp).card().clickable(role = Role.Button) { onOpen(r) }.padding(10.dp)) {
                            DishPicture(r.finalPhoto, r.title, Modifier.fillMaxWidth().height(112.dp), corner = 18.dp)
                            Text(r.titleNative ?: r.title, style = MaterialTheme.typography.titleMedium.copy(fontSize = 17.sp), color = AndaazColors.Text,
                                maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(start = 4.dp, end = 4.dp, top = 10.dp))
                            Text(pluralStringResource(R.plurals.learner_steps, r.steps.size, r.steps.size), style = MaterialTheme.typography.bodySmall,
                                color = AndaazColors.Sub, modifier = Modifier.padding(horizontal = 4.dp))
                        }
                    }
                }
            }
        }
        Spacer(Modifier.height(24.dp))
        TextAction(stringResource(R.string.switch_to_record), onSwitch, Modifier.align(Alignment.CenterHorizontally))
    }
}

/** The newest recipe, on the amber card. */
@Composable
private fun Featured(r: Recipe, onOpen: () -> Unit) {
    Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 20.dp).fillMaxWidth().clip(RoundedCornerShape(30.dp)).background(AndaazColors.Pri).padding(20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(8.dp).clip(CircleShape).background(AndaazColors.OnPri))
            Spacer(Modifier.width(8.dp))
            Text(stringResource(R.string.newest_from_family), style = MaterialTheme.typography.labelMedium.copy(fontSize = 13.sp, fontWeight = FontWeight.Bold), color = AndaazColors.OnPri)
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(r.titleNative ?: r.title, style = MaterialTheme.typography.headlineMedium.copy(fontSize = 30.sp, lineHeight = 32.sp, fontWeight = FontWeight.SemiBold),
                    color = AndaazColors.OnPri, maxLines = 3, overflow = TextOverflow.Ellipsis)
                r.steps.firstNotNullOfOrNull { it.momQuote }?.let {
                    Text("“$it”", style = MaterialTheme.typography.bodyMedium.copy(fontSize = 15.sp), color = AndaazColors.OnPri,
                        maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 6.dp))
                }
                Text(listOfNotNull(r.servings?.let { stringResource(R.string.for_people, it.toString()) },
                    pluralStringResource(R.plurals.learner_steps, r.steps.size, r.steps.size)).joinToString(" · "),
                    style = MaterialTheme.typography.labelMedium.copy(fontSize = 13.sp), color = AndaazColors.OnPri.copy(alpha = 0.85f),
                    modifier = Modifier.padding(top = 8.dp))
            }
            Spacer(Modifier.width(10.dp))
            DishPicture(r.finalPhoto, r.title, Modifier.size(112.dp), corner = 56.dp)
        }
        Spacer(Modifier.height(14.dp))
        Pill(stringResource(R.string.open_recipe), onClick = onOpen, modifier = Modifier.fillMaxWidth(), height = 46.dp,
            container = AndaazColors.OnPri, content = AndaazColors.Pri)
    }
}

/** Classic mode, as on the design canvas: hero, stats, "Cooking for", ingredients, "How Mom makes it". */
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

    Column(Modifier.fillMaxSize().background(AndaazColors.Bg)) {
        LazyColumn(Modifier.weight(1f)) {
            item {
                Box(Modifier.fillMaxWidth().height(300.dp).clip(RoundedCornerShape(bottomStart = 44.dp, bottomEnd = 44.dp)).background(AndaazColors.Chip),
                    contentAlignment = Alignment.Center) {
                    DishPicture(recipe.finalPhoto, recipe.title, Modifier.padding(top = 20.dp).size(230.dp), corner = 115.dp)
                }
                Column(Modifier.padding(start = 24.dp, end = 24.dp, top = 22.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(24.dp).clip(CircleShape).background(AndaazColors.Chip), contentAlignment = Alignment.Center) {
                            Text("M", style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold), color = AndaazColors.Accent)
                        }
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.from_mom), style = MaterialTheme.typography.labelMedium.copy(fontSize = 13.sp), color = AndaazColors.Sub)
                    }
                    Text(recipe.titleNative ?: recipe.title, color = AndaazColors.Text, modifier = Modifier.padding(top = 10.dp),
                        style = MaterialTheme.typography.displaySmall.copy(fontSize = 40.sp, lineHeight = 42.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-1.2).sp))
                    if (recipe.titleNative != null) Text(recipe.title, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Sub)
                    recipe.steps.firstNotNullOfOrNull { it.momQuote }?.let {
                        Text("“$it”", style = MaterialTheme.typography.bodyLarge.copy(fontSize = 17.sp), color = AndaazColors.Accent, modifier = Modifier.padding(top = 14.dp))
                    }
                    Row(Modifier.padding(top = 18.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        val total = recipe.steps.mapNotNull { it.expectedS }.sum()
                        Stat(stringResource(R.string.stat_time), if (total > 0) approx(total).removePrefix("~") else "–", Modifier.weight(1f))
                        Stat(stringResource(R.string.stat_steps), "${recipe.steps.size}", Modifier.weight(1f))
                        Stat(stringResource(R.string.stat_ingredients), "${recipe.ingredients.size}", Modifier.weight(1f))
                    }
                    ShareRow(base, repository) // base: the list's copy carries the role; scaled copies don't
                    if (recipe.video != null) {
                        // Her own recording, kept beside the recipe: the whole video, or just her voice.
                        Eyebrow(stringResource(R.string.moms_recording), Modifier.padding(top = 20.dp, bottom = 8.dp), color = AndaazColors.Sub)
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Pill(stringResource(R.string.watch_video), onClick = { listen = false; watchAll = true }, modifier = Modifier.weight(1f),
                                icon = Icons.Filled.PlayArrow, filled = false, height = 48.dp)
                            Pill(stringResource(R.string.listen), onClick = { listen = true }, modifier = Modifier.weight(1f),
                                icon = Icons.Filled.Headphones, filled = false, height = 48.dp)
                        }
                    }
                }
                Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 20.dp).fillMaxWidth().card(26.dp).padding(18.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Eyebrow(stringResource(R.string.cooking_for), color = AndaazColors.Sub)
                            Text("$servings ${stringResource(if (servings == 1) R.string.person else R.string.people)}",
                                style = MaterialTheme.typography.headlineMedium.copy(fontSize = 26.sp, fontWeight = FontWeight.SemiBold), color = AndaazColors.Text)
                        }
                        Row(Modifier.clip(RoundedCornerShape(26.dp)).background(AndaazColors.Chip).padding(4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            RoundIcon(Icons.Filled.Remove, stringResource(R.string.fewer_servings), enabled = servings > 1, size = 44.dp) { servings-- }
                            RoundIcon(Icons.Filled.Add, stringResource(R.string.more_servings), enabled = servings < 20, size = 44.dp,
                                container = AndaazColors.Pri, tint = AndaazColors.OnPri) { servings++ }
                        }
                    }
                    Row(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                        repeat(servings.coerceAtMost(12)) { Icon(Icons.Filled.Person, null, tint = AndaazColors.Pri, modifier = Modifier.size(22.dp)) }
                    }
                    if (offline) { Spacer(Modifier.height(8.dp)); Chip(stringResource(R.string.offline_amounts, baseServings)) }
                }
                Row(Modifier.padding(start = 24.dp, end = 24.dp, top = 24.dp, bottom = 8.dp), verticalAlignment = Alignment.Bottom) {
                    Text(stringResource(R.string.ingredients), style = MaterialTheme.typography.headlineMedium.copy(fontSize = 24.sp, fontWeight = FontWeight.SemiBold),
                        color = AndaazColors.Text, modifier = Modifier.weight(1f))
                    Text("${recipe.ingredients.size}", style = MaterialTheme.typography.labelMedium, color = AndaazColors.Sub)
                }
            }
            items(recipe.ingredients, key = { it.id }) { ing ->
                Column(Modifier.padding(horizontal = 16.dp)) {
                    Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(54.dp).clip(RoundedCornerShape(16.dp)).background(AndaazColors.Chip), contentAlignment = Alignment.Center) {
                            Text(ing.name.take(1).uppercase(), style = MaterialTheme.typography.titleLarge, color = AndaazColors.Accent)
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text(ing.name, style = MaterialTheme.typography.titleMedium.copy(fontSize = 16.sp, fontWeight = FontWeight.Bold), color = AndaazColors.Text)
                            ing.saidAs?.let { Text(stringResource(R.string.mom_said, it), style = MaterialTheme.typography.bodySmall, color = AndaazColors.Sub) }
                        }
                        Spacer(Modifier.width(10.dp))
                        Text(ing.amount.orEmpty(), style = MaterialTheme.typography.titleMedium.copy(fontSize = 19.sp), color = AndaazColors.Text,
                            textAlign = TextAlign.End, modifier = Modifier.widthIn(max = 120.dp))
                    }
                    HorizontalDivider(color = AndaazColors.Line)
                }
            }
            item {
                Text(stringResource(R.string.how_mom_makes_it), style = MaterialTheme.typography.headlineMedium.copy(fontSize = 24.sp, fontWeight = FontWeight.SemiBold),
                    color = AndaazColors.Text, modifier = Modifier.padding(start = 24.dp, end = 24.dp, top = 28.dp, bottom = 12.dp))
            }
            itemsIndexed(recipe.steps, key = { _, s -> s.id }) { i, step ->
                Row(Modifier.padding(horizontal = 24.dp).height(IntrinsicSize.Min)) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Box(Modifier.size(34.dp).clip(CircleShape).background(AndaazColors.Pri), contentAlignment = Alignment.Center) {
                            Text("${i + 1}", style = MaterialTheme.typography.titleMedium, color = AndaazColors.OnPri)
                        }
                        if (i < recipe.steps.lastIndex) Box(Modifier.padding(vertical = 4.dp).width(2.dp).weight(1f).background(AndaazColors.Line))
                    }
                    Spacer(Modifier.width(14.dp))
                    Column(Modifier.weight(1f).padding(bottom = 20.dp)) {
                        Text(step.title ?: step.instruction, style = MaterialTheme.typography.titleMedium.copy(fontSize = 17.sp, fontWeight = FontWeight.Bold),
                            color = AndaazColors.Text, modifier = Modifier.padding(top = 6.dp))
                        if (step.title != null) Text(step.instruction, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Text)
                        val meta = listOfNotNull(step.expectedS?.let(::approx), step.heat?.takeIf { it in setOf("low", "medium", "high") }
                            ?.let { stringResource(R.string.flame, it.replaceFirstChar(Char::uppercase)) })
                        if (meta.isNotEmpty()) Text(meta.joinToString("   "), style = MaterialTheme.typography.bodySmall, color = AndaazColors.Sub,
                            modifier = Modifier.padding(top = 4.dp))
                        step.momQuote?.let { Text("“$it”", style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Accent, modifier = Modifier.padding(top = 6.dp)) }
                        if (recipe.video != null && step.startS != null) {
                            Pill(stringResource(R.string.moms_clip), onClick = { clip = step }, icon = Icons.Filled.PlayArrow, filled = false, height = 40.dp,
                                modifier = Modifier.padding(top = 8.dp))
                        }
                    }
                }
            }
        }
        if (listen && recipe.video != null) ListenBar(recipe.video!!, onClose = { listen = false })
        Box(Modifier.fillMaxWidth().background(AndaazColors.Bg).padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 14.dp)) {
            Pill(stringResource(R.string.cook_live), onClick = { listen = false; onCook(recipe) }, modifier = Modifier.fillMaxWidth(), icon = Icons.Filled.Videocam)
        }
    }
    clip?.let { s ->
        ClipDialog(recipe.video!!, onClose = { clip = null }, startMs = (s.startS!! * 1000).toLong(), endMs = s.endS?.let { (it * 1000).toLong() })
    }
    if (watchAll) ClipDialog(recipe.video!!, onClose = { watchAll = false }, controls = true)
}

@Composable
private fun Stat(label: String, value: String, modifier: Modifier = Modifier) {
    Column(modifier.clip(RoundedCornerShape(18.dp)).border(1.dp, AndaazColors.Line, RoundedCornerShape(18.dp)).padding(12.dp)) {
        Text(label, style = MaterialTheme.typography.labelSmall.copy(fontSize = 12.sp, fontWeight = FontWeight.Normal, letterSpacing = 0.sp), color = AndaazColors.Sub)
        Text(value, style = MaterialTheme.typography.titleLarge.copy(fontSize = 20.sp), color = AndaazColors.Text, maxLines = 1)
    }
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

/** Set-up, as the canvas's "Live · set up": prop the phone, check it's level, start. Ingredients come per step. */
@Composable
fun GetReadyScreen(recipe: Recipe, speaker: Speaker, onStart: () -> Unit) {
    DarkWhileShown()
    val title = stringResource(R.string.prop_phone)
    val body = stringResource(R.string.prop_phone_body)
    LaunchedEffect(Unit) { speaker.speak("$title. $body") }
    val level by rememberLevel()
    Box(Modifier.fillMaxSize().background(AndaazColors.Cam)) {
        Column(Modifier.fillMaxSize().padding(start = 20.dp, end = 20.dp, top = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.clip(RoundedCornerShape(16.dp)).background(Color.White.copy(alpha = 0.08f)).padding(horizontal = 14.dp, vertical = 10.dp)) {
                Eyebrow(stringResource(R.string.set_up), color = AndaazColors.Text)
            }
            Spacer(Modifier.height(18.dp))
            Text(title, style = MaterialTheme.typography.displaySmall.copy(fontSize = 32.sp, fontWeight = FontWeight.SemiBold), color = AndaazColors.Text, textAlign = TextAlign.Center)
            Text(body, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, textAlign = TextAlign.Center,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp))
            Spacer(Modifier.height(18.dp))
            LevelGuide(level)
            Text(stringResource(if (level.ok) R.string.steady_level else R.string.tilt_level), style = MaterialTheme.typography.labelMedium,
                color = if (level.ok) AndaazColors.Ok else AndaazColors.Ov, modifier = Modifier.padding(top = 8.dp))
        }
        Column(Modifier.align(Alignment.BottomCenter).padding(12.dp).fillMaxWidth().clip(RoundedCornerShape(30.dp))
            .background(Color(0xE617110C)).border(1.dp, AndaazColors.Ov.copy(alpha = 0.22f), RoundedCornerShape(30.dp)).padding(18.dp)) {
            SetupCheck(stringResource(R.string.check_level), stringResource(if (level.ok) R.string.level_ok else R.string.level_tilted), level.ok)
            SetupCheck(stringResource(R.string.check_steps), "${recipe.steps.size}", true)
            SetupCheck(stringResource(R.string.check_ingredients), stringResource(R.string.check_ingredients_value), true)
            Spacer(Modifier.height(12.dp))
            Pill(stringResource(R.string.start_cooking), onClick = { speaker.stop(); onStart() }, modifier = Modifier.fillMaxWidth(),
                trailing = Icons.AutoMirrored.Filled.ArrowForward, container = AndaazColors.Ov, content = Color(0xFF21160E))
        }
    }
}

@Composable
private fun SetupCheck(label: String, value: String, ok: Boolean) {
    Row(Modifier.fillMaxWidth().height(40.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(24.dp).clip(CircleShape).background(if (ok) AndaazColors.Ok else AndaazColors.Ov), contentAlignment = Alignment.Center) {
            Icon(Icons.Filled.Check, null, tint = Color(0xFF17110C), modifier = Modifier.size(14.dp))
        }
        Spacer(Modifier.width(12.dp))
        Text(label, style = MaterialTheme.typography.labelLarge.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold), color = AndaazColors.Text, modifier = Modifier.weight(1f))
        Text(value, style = MaterialTheme.typography.bodySmall, color = AndaazColors.Sub)
    }
}

/** Finished, as the canvas's "Finished": the dish, how long it took, back to the recipes. */
@Composable
fun DoneScreen(recipe: Recipe, cookedMs: Long, onBack: () -> Unit) {
    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).padding(start = 20.dp, end = 20.dp, top = 20.dp, bottom = 28.dp),
        horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.fillMaxWidth()) { CircleButton(Icons.Filled.Close, stringResource(R.string.close), onBack) }
        Spacer(Modifier.height(24.dp))
        Box(Modifier.size(196.dp).clip(CircleShape).background(AndaazColors.Chip).border(3.dp, AndaazColors.Surf, CircleShape), contentAlignment = Alignment.Center) {
            DishPicture(recipe.finalPhoto, recipe.title, Modifier.size(172.dp), corner = 86.dp)
        }
        Spacer(Modifier.height(26.dp))
        Text(
            buildAnnotatedString {
                append(stringResource(R.string.you_cooked)); append(" ")
                withStyle(SpanStyle(color = AndaazColors.Accent)) { append(recipe.titleNative ?: recipe.title) }
            },
            style = MaterialTheme.typography.displaySmall.copy(fontSize = 36.sp, lineHeight = 40.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-1).sp),
            color = AndaazColors.Text, textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(8.dp))
        Text(stringResource(R.string.cooked_in, approx(cookedMs / 1000.0).removePrefix("~")), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub)
        Spacer(Modifier.weight(1f))
        Pill(stringResource(R.string.back_to_recipes), onClick = onBack, modifier = Modifier.fillMaxWidth())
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

/** Owner: a Share button that sends the recipe's link. Someone it was shared with: a quiet label instead. */
@Composable
private fun ShareRow(recipe: Recipe, repository: AndaazRepository) {
    if (recipe.role == "shared") {
        Eyebrow(stringResource(R.string.shared_by_family), Modifier.padding(top = 16.dp), color = AndaazColors.Sub)
        return
    }
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    val failed = stringResource(R.string.share_failed)
    val title = recipe.titleNative ?: recipe.title
    Pill(stringResource(if (busy) R.string.share_making else R.string.share_recipe), onClick = {
        if (!busy) {
            busy = true
            scope.launch {
                val url = repository.share(recipe.id)
                busy = false
                if (url == null) {
                    Toast.makeText(context, failed, Toast.LENGTH_SHORT).show()
                } else {
                    val send = Intent(Intent.ACTION_SEND).setType("text/plain")
                        .putExtra(Intent.EXTRA_TEXT, context.getString(R.string.share_text, title, url))
                    context.startActivity(Intent.createChooser(send, null))
                }
            }
        }
    }, modifier = Modifier.padding(top = 16.dp).fillMaxWidth(), icon = Icons.Filled.Share, filled = false, height = 48.dp)
}
