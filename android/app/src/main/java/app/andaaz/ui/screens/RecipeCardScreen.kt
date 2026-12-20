package app.andaaz.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.material3.HorizontalDivider
import app.andaaz.ui.components.TextAction
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.data.Recipe
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.HoldToTalk
import app.andaaz.ui.components.QuietButton
import app.andaaz.ui.theme.AndaazColors
import app.andaaz.voice.Speaker
import app.andaaz.voice.VoiceInput

/** Read-only recipe in mom's own words. No ml or grams: those are for the learner. */
@Composable
fun RecipeCardScreen(recipe: Recipe, speaker: Speaker, voice: VoiceInput, onReportProblem: (String) -> Unit) {
    var reading by remember { mutableStateOf(false) }
    var reporting by remember { mutableStateOf(false) }
    val ingredientsLabel = stringResource(R.string.ingredients)
    val stepsLabel = stringResource(R.string.steps)

    if (reporting) {
        Column(Modifier.fillMaxSize().padding(horizontal = 24.dp, vertical = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.weight(1f))
            Text(stringResource(R.string.tell_what_is_wrong), style = MaterialTheme.typography.displaySmall,
                color = AndaazColors.Text, textAlign = TextAlign.Center)
            Spacer(Modifier.height(36.dp))
            HoldToTalk(voice, onResult = { heard -> if (!heard.isNullOrBlank()) { onReportProblem(heard); reporting = false } })
            Spacer(Modifier.weight(1f))
            TextAction(stringResource(R.string.skip), onClick = { reporting = false })
        }
        return
    }

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = 22.dp, vertical = 16.dp)) {
        item {
            FramePicture(recipe.finalPhoto, Modifier.fillMaxWidth().height(200.dp), corner = 24.dp)
            Spacer(Modifier.height(18.dp))
            Text(recipe.titleNative ?: recipe.title, style = MaterialTheme.typography.displaySmall, color = AndaazColors.Text)
            recipe.servings?.let {
                Spacer(Modifier.height(4.dp))
                Text(stringResource(R.string.for_people, it.toString()), style = MaterialTheme.typography.titleMedium, color = AndaazColors.Sub)
            }
            Spacer(Modifier.height(18.dp))
            BigButton(
                text = stringResource(if (reading) R.string.stop_reading else R.string.read_aloud),
                icon = if (reading) Icons.Filled.Stop else Icons.AutoMirrored.Filled.VolumeUp,
                onClick = {
                    if (reading) { speaker.stop(); reading = false } else {
                        reading = true
                        val text = buildString {
                            append(recipe.titleNative ?: recipe.title).append(". ")
                            append(ingredientsLabel).append(": ")
                            append(recipe.ingredients.joinToString(", ") { it.saidAs ?: it.name }).append(". ")
                            append(stepsLabel).append(". ")
                            recipe.steps.forEachIndexed { i, s -> append("${i + 1}. ${s.instruction} ") }
                        }
                        speaker.speak(text) { reading = false }
                    }
                },
            )
            SectionTitle(ingredientsLabel)
        }
        items(recipe.ingredients, key = { it.id }) { ing ->
            Column(Modifier.fillMaxWidth().padding(vertical = 12.dp)) {
                Text(ing.saidAs ?: ing.name, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text)
                if (ing.saidAs != null) Text(ing.name, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
            }
            HorizontalDivider(color = AndaazColors.Line)
        }
        item { SectionTitle(stepsLabel) }
        itemsIndexed(recipe.steps, key = { _, it -> it.id }) { i, step ->
            Column(Modifier.fillMaxWidth().padding(vertical = 14.dp)) {
                if (step.picture != null) {
                    FramePicture(step.picture, Modifier.fillMaxWidth().aspectRatio(16f / 9f))
                    Spacer(Modifier.height(12.dp))
                }
                Row(verticalAlignment = Alignment.Top) {
                    Text("${i + 1}", style = MaterialTheme.typography.titleLarge, color = AndaazColors.Accent, modifier = Modifier.width(36.dp))
                    Text(step.instruction, style = MaterialTheme.typography.bodyLarge, color = AndaazColors.Text)
                }
            }
            HorizontalDivider(color = AndaazColors.Line)
        }
        item {
            Spacer(Modifier.height(20.dp))
            QuietButton(stringResource(R.string.something_wrong), onClick = { speaker.stop(); reporting = true }, Modifier.fillMaxWidth())
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(text, style = MaterialTheme.typography.headlineMedium, color = AndaazColors.Text, modifier = Modifier.padding(top = 28.dp, bottom = 4.dp))
}
