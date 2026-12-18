package app.andaaz.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/** "Studio" (docs/design/ui-themes.pdf, theme 1) in its winter version: a winter-night blue-black, saffron means "press here",
 * ember for recording, fog grey-blue for secondary text. */
object AndaazColors {
    val Bg = Color(0xFF141822)
    val Surf = Color(0xFF232838)
    val Line = Color(0xFF2C3242)
    val Text = Color(0xFFF4F2EE)
    val Sub = Color(0xFFAEB7C8)
    val Pri = Color(0xFFFFB020)
    val OnPri = Color(0xFF231A00)
    val Rec = Color(0xFFE2532D)
    val Chip = Color(0xFF2B2414)
    val OnChip = Color(0xFFFFC857)
    val Cam = Color(0xFF3B3027)
    val Ok = Color(0xFF4ADE80)
    val Idle = Color(0xFF586074)
    val Fog = Color(0xFFC9D2E3) // steam
    val Chai = Color(0xFFD9A15A) // the chai-cup timer
    val Stitch = Color(0xFF222838) // rajai pattern
    val Ov = Color(0xFFFFB020) // overlays drawn on the camera view
}

private val Scheme = darkColorScheme(
    primary = AndaazColors.Pri,
    onPrimary = AndaazColors.OnPri,
    secondary = AndaazColors.OnChip,
    onSecondary = AndaazColors.OnPri,
    background = AndaazColors.Bg,
    onBackground = AndaazColors.Text,
    surface = AndaazColors.Bg,
    onSurface = AndaazColors.Text,
    surfaceVariant = AndaazColors.Surf,
    onSurfaceVariant = AndaazColors.Sub,
    surfaceContainerHigh = AndaazColors.Surf,
    outline = AndaazColors.Line,
    error = AndaazColors.Rec,
)

// shortcut: system sans stands in for Manrope (headings) and Mukta (body); bundle them in res/font once downloaded.
private val Head = FontFamily.SansSerif
private val Body = FontFamily.SansSerif

// Large sizes throughout: mom's side is read at arm's length, often with wet hands.
private val Type = Typography(
    displaySmall = TextStyle(fontFamily = Head, fontSize = 34.sp, lineHeight = 40.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.5).sp),
    headlineMedium = TextStyle(fontFamily = Head, fontSize = 28.sp, lineHeight = 34.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.3).sp),
    titleLarge = TextStyle(fontFamily = Head, fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.SemiBold),
    titleMedium = TextStyle(fontFamily = Head, fontSize = 18.sp, lineHeight = 24.sp, fontWeight = FontWeight.SemiBold),
    bodyLarge = TextStyle(fontFamily = Body, fontSize = 19.sp, lineHeight = 28.sp),
    bodyMedium = TextStyle(fontFamily = Body, fontSize = 16.sp, lineHeight = 23.sp),
    labelLarge = TextStyle(fontFamily = Head, fontSize = 20.sp, lineHeight = 26.sp, fontWeight = FontWeight.Bold),
    labelMedium = TextStyle(fontFamily = Head, fontSize = 15.sp, lineHeight = 20.sp, fontWeight = FontWeight.SemiBold),
)

@Composable
fun AndaazTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = Scheme, typography = Type, content = content)
}
