package app.andaaz.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.andaaz.R
import app.andaaz.ui.theme.AndaazColors
import coil.compose.AsyncImage

/*
 * The pieces of the "Andaaz app UI" design canvas: pill buttons, round icon buttons, small uppercase
 * labels, and the dish illustrations that stand in until a recipe has its own photo.
 */

/** The illustration for a recipe without a photo, picked from its name. */
fun dishArt(title: String?): Int {
    val t = title.orEmpty().lowercase()
    return when {
        "chai" in t || "tea" in t || "चाय" in t -> R.drawable.art_dish_chai
        "paratha" in t || "roti" in t || "chapati" in t || "chilla" in t || "dosa" in t -> R.drawable.art_dish_paratha
        "poha" in t || "upma" in t || "rice" in t || "khichdi" in t || "pulao" in t -> R.drawable.art_dish_poha
        "dal" in t || "rajma" in t || "curry" in t || "chole" in t || "rasam" in t -> R.drawable.art_dish_rajma
        else -> R.drawable.art_dish_halwa
    }
}

/** The recipe's photo when there is one, else its illustration, on the soft tile colour. */
@Composable
fun DishPicture(photo: Any?, title: String?, modifier: Modifier = Modifier, corner: Dp = 18.dp, artScale: Float = 0.9f) {
    Box(modifier.clip(RoundedCornerShape(corner)).background(AndaazColors.Chip), contentAlignment = Alignment.Center) {
        // The drawing shows while the photo loads (the server is in Sydney) and stays if it fails.
        Image(painterResource(dishArt(title)), contentDescription = null, modifier = Modifier.fillMaxSize(artScale))
        if (photo != null) {
            AsyncImage(model = photo, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        }
    }
}

/** The kadhai on the welcome screen. */
@Composable
fun HeroArt(modifier: Modifier = Modifier) {
    Image(painterResource(if (AndaazColors.dark) R.drawable.art_hero_dark else R.drawable.art_hero_light),
        contentDescription = null, modifier = modifier)
}

/** Small uppercase label in the accent colour ("COOKING FOR"). */
@Composable
fun Eyebrow(text: String, modifier: Modifier = Modifier, color: Color = AndaazColors.Accent) {
    Text(text.uppercase(), modifier = modifier, color = color,
        style = MaterialTheme.typography.labelSmall.copy(fontSize = 12.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.6.sp))
}

/** The main action: a 58 dp amber pill. [filled] false draws the outlined variant. */
@Composable
fun Pill(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, icon: ImageVector? = null, filled: Boolean = true,
         trailing: ImageVector? = null, height: Dp = 58.dp, container: Color = AndaazColors.Pri, content: Color = AndaazColors.OnPri) {
    val bg = if (filled) container else Color.Transparent
    val fg = if (filled) content else AndaazColors.Text
    Row(
        modifier.heightIn(min = height).clip(CircleShape).background(bg)
            .then(if (filled) Modifier else Modifier.border(BorderStroke(1.5.dp, AndaazColors.Line), CircleShape))
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 20.dp),
        horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) { Icon(icon, null, tint = fg, modifier = Modifier.size(20.dp)); Spacer(Modifier.width(10.dp)) }
        Text(text, color = fg, style = MaterialTheme.typography.labelLarge.copy(fontSize = 17.sp))
        if (trailing != null) { Spacer(Modifier.width(10.dp)); Icon(trailing, null, tint = fg, modifier = Modifier.size(18.dp)) }
    }
}

/** A 44 dp round icon button on the card colour with a hairline border. */
@Composable
fun CircleButton(icon: ImageVector, label: String, onClick: () -> Unit, modifier: Modifier = Modifier, size: Dp = 44.dp,
                 container: Color = AndaazColors.Surf, tint: Color = AndaazColors.Text, border: Boolean = true) {
    Box(
        modifier.size(size).clip(CircleShape).background(container)
            .then(if (border) Modifier.border(1.dp, AndaazColors.Line, CircleShape) else Modifier)
            .clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = tint, modifier = Modifier.size(size * 0.42f)) }
}

/** A rounded card on the card colour with a hairline border. */
fun Modifier.card(corner: Dp = 24.dp): Modifier =
    this.clip(RoundedCornerShape(corner)).background(AndaazColors.Surf).border(1.dp, AndaazColors.Line, RoundedCornerShape(corner))

/** Spacer helper for one-off gaps in column layouts. */
@Composable
fun Gap(h: Dp) = Spacer(Modifier.height(h))

@Composable
internal fun FullWidth(content: @Composable () -> Unit) = Box(Modifier.fillMaxWidth()) { content() }
