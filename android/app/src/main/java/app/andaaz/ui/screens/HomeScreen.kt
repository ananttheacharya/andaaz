package app.andaaz.ui.screens

import androidx.compose.foundation.background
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.FiberManualRecord
import androidx.compose.material.icons.filled.Link
import androidx.compose.material.icons.filled.VideoLibrary
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import app.andaaz.R
import app.andaaz.data.Recipe
import app.andaaz.data.RecipeStatus
import app.andaaz.ui.components.BigButton
import app.andaaz.ui.components.FramePicture
import app.andaaz.ui.components.QuietButton
import app.andaaz.ui.theme.AndaazColors

@Composable
fun HomeScreen(
    recipes: List<Recipe>,
    onRecord: () -> Unit,
    onChooseVideo: () -> Unit,
    onPasteLink: () -> Unit,
    onOpen: (Recipe) -> Unit,
) {
    Column(Modifier.fillMaxSize().padding(horizontal = 20.dp, vertical = 24.dp)) {
        Text(stringResource(R.string.home_title), style = MaterialTheme.typography.displaySmall, color = AndaazColors.Umber)
        Spacer(Modifier.height(16.dp))
        if (recipes.isEmpty()) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(stringResource(R.string.home_empty), style = MaterialTheme.typography.bodyLarge, color = AndaazColors.UmberSoft)
            }
        } else {
            LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                items(recipes, key = { it.id }) { RecipeRow(it, onClick = { onOpen(it) }) }
            }
        }
        Spacer(Modifier.height(16.dp))
        BigButton(
            text = stringResource(R.string.home_record),
            onClick = onRecord,
            icon = Icons.Filled.FiberManualRecord,
            container = AndaazColors.Chili,
            content = AndaazColors.Card,
            modifier = Modifier.height(96.dp),
        )
        Spacer(Modifier.height(12.dp))
        QuietButton(stringResource(R.string.home_choose_video), onChooseVideo, Modifier.fillMaxWidth(), Icons.Filled.VideoLibrary)
        Spacer(Modifier.height(12.dp))
        QuietButton(stringResource(R.string.home_paste_link), onPasteLink, Modifier.fillMaxWidth(), Icons.Filled.Link)
    }
}

@Composable
private fun RecipeRow(recipe: Recipe, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).background(AndaazColors.Card)
            .clickable(enabled = recipe.status != RecipeStatus.Processing, onClick = onClick).padding(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        FramePicture(recipe.finalPhoto, Modifier.size(84.dp))
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(recipe.titleNative ?: recipe.title, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Ink)
            val sub = when (recipe.status) {
                RecipeStatus.Processing -> stringResource(R.string.home_processing)
                RecipeStatus.NeedsAnswers -> stringResource(R.string.home_questions, recipe.openQuestions.size)
                RecipeStatus.Ready -> null
            }
            if (sub != null) {
                Text(
                    sub, style = MaterialTheme.typography.bodyMedium,
                    color = if (recipe.status == RecipeStatus.NeedsAnswers) AndaazColors.AmberDeep else AndaazColors.UmberSoft,
                )
            }
        }
    }
}
