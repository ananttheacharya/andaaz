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
) {
    Column(Modifier.fillMaxSize().rajai().padding(horizontal = 22.dp, vertical = 20.dp)) {
        Text(stringResource(R.string.home_title), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
        Text(stringResource(R.string.home_sub), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
        Spacer(Modifier.height(12.dp))
        if (recipes.isEmpty()) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(stringResource(R.string.home_empty), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Sub, textAlign = TextAlign.Center)
            }
        } else {
            LazyColumn(Modifier.weight(1f)) {
                items(recipes, key = { it.id }) { r ->
                    RecipeRow(r, onClick = { onOpen(r) })
                    HorizontalDivider(color = AndaazColors.Line)
                }
            }
        }
        Spacer(Modifier.height(20.dp))
        val record = stringResource(R.string.home_record)
        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
            RecordRing(record, onClick = onRecord)
            Spacer(Modifier.height(10.dp))
            Text(record, style = MaterialTheme.typography.titleMedium, color = AndaazColors.Text)
            Spacer(Modifier.height(18.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                QuietButton(stringResource(R.string.home_video_short), onChooseVideo, icon = Icons.Filled.VideoLibrary)
                QuietButton(stringResource(R.string.home_link_short), onPasteLink, icon = Icons.Filled.Link)
            }
            Spacer(Modifier.height(6.dp))
            TextAction(stringResource(R.string.switch_to_cook), onSwitch)
        }
    }
}

@Composable
private fun RecipeRow(recipe: Recipe, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(enabled = recipe.status != RecipeStatus.Processing, onClick = onClick)
            .padding(vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        FramePicture(recipe.finalPhoto, Modifier.size(62.dp), corner = 14.dp)
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(recipe.titleNative ?: recipe.title, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text)
            Spacer(Modifier.height(4.dp))
            when (recipe.status) {
                RecipeStatus.Processing -> WritingUp(recipe)
                RecipeStatus.NeedsAnswers -> Chip(pluralStringResource(R.plurals.home_questions, recipe.openQuestions.size, recipe.openQuestions.size))
                RecipeStatus.Ready -> recipe.servings?.let {
                    Text(stringResource(R.string.for_people, it.toString()), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
                }
            }
        }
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
