package app.andaaz.ui.screens

import app.andaaz.ui.components.rajai
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Link
import androidx.compose.material.icons.filled.VideoLibrary
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.runtime.Composable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.Icon
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.background
import app.andaaz.ui.components.DishPicture
import androidx.compose.ui.unit.sp
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.Color
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.LinearEasing
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.border
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringArrayResource
import kotlinx.coroutines.delay
import kotlin.math.exp
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.ui.components.Chip
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.QuietButton
import app.andaaz.ui.components.RecordRing
import app.andaaz.ui.components.TextAction
import app.andaaz.ui.theme.AndaazColors

@Composable
fun HomeScreen(
    recipes: List<Recipe>,
    onRecord: () -> Unit,
    onChooseVideo: () -> Unit,
    onPasteLink: () -> Unit,
    onOpen: (Recipe) -> Unit,
    onSwitch: () -> Unit,
    onProfile: () -> Unit = {},
) {
    // As the design canvas's "Maa · home": a big record button, two ways to bring a video, her recipes below.
    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).padding(start = 20.dp, end = 20.dp, top = 20.dp, bottom = 16.dp)) {
        Row(verticalAlignment = Alignment.Top) {
        Column(Modifier.weight(1f).padding(horizontal = 4.dp)) {
            Text(
                buildAnnotatedString {
                    append(stringResource(R.string.home_title_a))
                    withStyle(SpanStyle(color = AndaazColors.Accent)) { append(stringResource(R.string.home_title_b)) }
                },
                style = MaterialTheme.typography.displaySmall.copy(fontSize = 38.sp, lineHeight = 42.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-1).sp),
                color = AndaazColors.Text,
            )
            Text(stringResource(R.string.home_sub), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub)
        }
        app.andaaz.ui.components.ProfileButton(onProfile)
        }
        Column(Modifier.weight(1f).fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
            RecordButton(stringResource(R.string.home_record), onRecord)
            Spacer(Modifier.height(16.dp))
            Text(stringResource(R.string.home_record), style = MaterialTheme.typography.headlineMedium.copy(fontSize = 28.sp), color = AndaazColors.Text)
            Text(stringResource(R.string.welcome_record_sub), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, textAlign = TextAlign.Center)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Tile(stringResource(R.string.home_choose_video), Icons.Filled.VideoLibrary, onChooseVideo, Modifier.weight(1f))
            Tile(stringResource(R.string.home_paste_link), Icons.Filled.Link, onPasteLink, Modifier.weight(1f))
        }
        Text(stringResource(R.string.home_title), style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.Bold), color = AndaazColors.Text,
            modifier = Modifier.padding(start = 4.dp, end = 4.dp, top = 22.dp, bottom = 10.dp))
        if (recipes.isEmpty()) {
            Text(stringResource(R.string.home_empty), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub, modifier = Modifier.padding(horizontal = 4.dp))
        } else {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                recipes.forEach { r -> RecipeCard(r, onClick = { onOpen(r) }) }
            }
        }
        TextAction(stringResource(R.string.switch_to_cook), onSwitch, Modifier.align(Alignment.CenterHorizontally))
    }
}

/** Two rings that breathe outwards, a dashed plate, the amber disc and the red record dot. */
@Composable
private fun RecordButton(label: String, onClick: () -> Unit) {
    val pulse = rememberInfiniteTransition(label = "pulse")
    val t by pulse.animateFloat(0f, 1f, infiniteRepeatable(tween(2400, easing = LinearEasing)), label = "t")
    Box(Modifier.size(196.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = label, onClick = onClick)
        .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        for (phase in listOf(0f, 0.5f)) {
            val p = (t + phase) % 1f
            Box(Modifier.fillMaxSize().graphicsLayer { scaleX = 0.85f + 0.5f * p; scaleY = 0.85f + 0.5f * p; alpha = 0.6f * (1 - p) }
                .border(3.dp, AndaazColors.Pri, CircleShape))
        }
        Box(Modifier.padding(10.dp).fillMaxSize().clip(CircleShape).background(AndaazColors.Chip)
            .border(2.dp, AndaazColors.Accent.copy(alpha = 0.6f), CircleShape))
        Box(Modifier.padding(30.dp).fillMaxSize().clip(CircleShape).background(AndaazColors.Pri))
        Box(Modifier.size(52.dp).clip(CircleShape).background(Color(0xFFB23A22)).border(5.dp, AndaazColors.OnPri, CircleShape))
    }
}

@Composable
private fun Tile(text: String, icon: androidx.compose.ui.graphics.vector.ImageVector, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Row(modifier.heightIn(min = 64.dp).clip(RoundedCornerShape(22.dp)).background(AndaazColors.Surf).border(1.5.dp, AndaazColors.Line, RoundedCornerShape(22.dp))
        .clickable(role = Role.Button, onClick = onClick), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = AndaazColors.Accent, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(10.dp))
        Text(text, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text, modifier = Modifier.padding(vertical = 8.dp))
    }
}

@Composable
private fun RecipeCard(recipe: Recipe, onClick: () -> Unit) {
    Column(Modifier.width(150.dp).clip(RoundedCornerShape(20.dp)).background(AndaazColors.Surf).border(1.dp, AndaazColors.Line, RoundedCornerShape(20.dp))
        .clickable(enabled = recipe.status != RecipeStatus.Processing, onClick = onClick).padding(8.dp)) {
        Box {
            DishPicture(recipe.finalPhoto, recipe.title, Modifier.fillMaxWidth().height(76.dp), corner = 14.dp, artScale = 1f)
            if (recipe.status == RecipeStatus.NeedsAnswers) {
                // Inside the card, so the scrolling row never clips it.
                Text(pluralStringResource(R.plurals.home_questions, recipe.openQuestions.size, recipe.openQuestions.size),
                    style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold), color = Color(0xFFFFF6EC), maxLines = 1,
                    modifier = Modifier.align(Alignment.TopStart).padding(6.dp).clip(RoundedCornerShape(10.dp))
                        .background(Color(0xFFB23A22)).padding(horizontal = 8.dp, vertical = 2.dp))
            }
        }
        Text(recipe.titleNative ?: recipe.title, style = MaterialTheme.typography.labelLarge.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold),
            color = AndaazColors.Text, textAlign = TextAlign.Center, maxLines = 2, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
        if (recipe.status == RecipeStatus.Processing) WritingUp(recipe)
    }
}

/** Order of the server's processing stages; the bar fills one segment per stage. */
private val STAGES = listOf("uploading", "preparing", "listening", "writing", "voicing")

/**
 * A recipe being written up: a filling bar and a line that changes every few seconds, so mom sees it working.
 * Uses the server's stage when it sends one; otherwise estimates from time (a few minutes on the server).
 * Never shows an error (docs/mom-ux.md): a stuck or failed capture just keeps "writing".
 */
@Composable
private fun WritingUp(recipe: Recipe) {
    val since = remember(recipe.id) { System.currentTimeMillis() }
    var now by remember { mutableLongStateOf(since) }
    LaunchedEffect(recipe.id) { while (true) { delay(2_500); now = System.currentTimeMillis() } }
    val elapsedS = (now - since) / 1000.0
    val known = STAGES.indexOf(recipe.stage)
    // shortcut: without a server stage, time decides; ~3 min time constant fits a short clip on the t3.micro server.
    val guess = (1 - exp(-elapsedS / 180.0)).coerceAtMost(0.95)
    val index = if (known >= 0) known else (1 + (guess * (STAGES.size - 1)).toInt()).coerceAtMost(STAGES.lastIndex)
    val target = if (known >= 0) (known + 0.5f) / STAGES.size else guess.toFloat()
    val progress by animateFloatAsState(target, tween(900), label = "writing-up")
    val lines = stringArrayResource(
        when (STAGES[index]) {
            "uploading" -> R.array.progress_uploading
            "preparing" -> R.array.progress_preparing
            "listening" -> R.array.progress_listening
            "writing" -> R.array.progress_writing
            else -> R.array.progress_voicing
        },
    )
    Text(lines[((now - since) / 2_500 % lines.size).toInt()], style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
    Spacer(Modifier.height(8.dp))
    LinearProgressIndicator(
        progress = { progress },
        modifier = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape),
        color = AndaazColors.Pri, trackColor = AndaazColors.Line, drawStopIndicator = {},
    )
}
