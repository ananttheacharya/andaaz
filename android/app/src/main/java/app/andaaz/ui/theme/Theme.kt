package app.andaaz.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/** Beige, umber and amber, as in docs/tech-stack.md. */
object AndaazColors {
    val Beige = Color(0xFFF6EEDF)
    val BeigeDeep = Color(0xFFEBDDC4)
    val Umber = Color(0xFF5B3A29)
    val UmberSoft = Color(0xFF8A6A57)
    val Amber = Color(0xFFE39B2D)
    val AmberDeep = Color(0xFF9A5B0A) // 4.7:1 on Beige; the old C07A12 was 3:1
    val Ink = Color(0xFF2B1D14)
    val Leaf = Color(0xFF4E7D3A)
    val Chili = Color(0xFFB8402A)
    val Card = Color(0xFFFFFBF4)
}

private val Scheme = lightColorScheme(
    primary = AndaazColors.Amber,
    onPrimary = AndaazColors.Ink,
    secondary = AndaazColors.Umber,
    onSecondary = AndaazColors.Beige,
    background = AndaazColors.Beige,
    onBackground = AndaazColors.Ink,
    surface = AndaazColors.Card,
    onSurface = AndaazColors.Ink,
    surfaceVariant = AndaazColors.BeigeDeep,
    onSurfaceVariant = AndaazColors.UmberSoft,
    error = AndaazColors.Chili,
)

// Large sizes throughout: mom's side is read at arm's length, often with wet hands.
private val Type = Typography(
    displaySmall = TextStyle(fontSize = 34.sp, lineHeight = 42.sp, fontWeight = FontWeight.Bold),
    headlineMedium = TextStyle(fontSize = 28.sp, lineHeight = 36.sp, fontWeight = FontWeight.SemiBold),
    titleLarge = TextStyle(fontSize = 24.sp, lineHeight = 32.sp, fontWeight = FontWeight.SemiBold),
    titleMedium = TextStyle(fontSize = 20.sp, lineHeight = 28.sp, fontWeight = FontWeight.Medium),
    bodyLarge = TextStyle(fontSize = 20.sp, lineHeight = 30.sp),
    bodyMedium = TextStyle(fontSize = 17.sp, lineHeight = 25.sp),
    labelLarge = TextStyle(fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.SemiBold),
)

@Composable
fun AndaazTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = Scheme, typography = Type, content = content)
}
