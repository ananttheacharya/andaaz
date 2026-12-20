package app.andaaz.ui.theme

import android.app.Activity
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.ExperimentalTextApi
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.Hyphens
import androidx.compose.ui.text.style.LineBreak
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import app.andaaz.R

/** One palette of the warm kitchen look (design canvas "Andaaz app UI"): cream and brown by day, roasted brown by night. */
class Palette(
    val bg: Color, val surf: Color, val line: Color, val text: Color, val sub: Color,
    val pri: Color, val onPri: Color, val rec: Color, val chip: Color, val onChip: Color,
    val ok: Color, val idle: Color, val fog: Color, val stitch: Color,
) {
    companion object {
        val Light = Palette(
            bg = Color(0xFFF5ECDD), surf = Color(0xFFFFFAF1), line = Color(0xFFE0CCAE), text = Color(0xFF2A1A0F),
            sub = Color(0xFF6B5442), pri = Color(0xFFD49A3A), onPri = Color(0xFF241509), rec = Color(0xFFB8452A),
            chip = Color(0xFFF0DCB6), onChip = Color(0xFF8F5410), ok = Color(0xFF3E7B3A), idle = Color(0xFFB3A08A),
            fog = Color(0xFFC9B9A3), stitch = Color(0xFFEFE2CC),
        )
        val Dark = Palette(
            bg = Color(0xFF17110C), surf = Color(0xFF221912), line = Color(0xFF3A2B20), text = Color(0xFFF4E7D2),
            sub = Color(0xFFB9A48B), pri = Color(0xFFE7B04F), onPri = Color(0xFF21160E), rec = Color(0xFFE2674A),
            chip = Color(0xFF2A1E15), onChip = Color(0xFFE9B65A), ok = Color(0xFFA8D59A), idle = Color(0xFF6E5C4B),
            fog = Color(0xFFD9CBB5), stitch = Color(0xFF2D2118),
        )
    }
}

/**
 * The app's colours by role. They follow the phone's light or dark setting; camera screens force dark
 * ([DarkWhileShown]). Plain getters over snapshot state, so drawing code outside composition can use them too.
 * Pri means "press here", Rec is recording, OnChip is the warm brown for small highlights.
 */
object AndaazColors {
    internal var systemDark by mutableStateOf(false)
    internal var forcedDark by mutableIntStateOf(0)
    val palette: Palette get() = if (systemDark || forcedDark > 0) Palette.Dark else Palette.Light
    val dark: Boolean get() = palette === Palette.Dark

    val Bg get() = palette.bg
    val Surf get() = palette.surf
    val Line get() = palette.line
    val Text get() = palette.text
    val Sub get() = palette.sub
    val Pri get() = palette.pri
    val OnPri get() = palette.onPri
    val Rec get() = palette.rec
    val Chip get() = palette.chip
    val OnChip get() = palette.onChip
    /** Accent for text, icons and outlines on the page: Pri is a fill colour and too light for text on cream. */
    val Accent get() = if (dark) palette.pri else palette.onChip
    val Ok get() = palette.ok
    val Idle get() = palette.idle
    val Fog get() = palette.fog // steam
    val Stitch get() = palette.stitch // rajai pattern
    val Cam = Color(0xFF17110C) // behind the camera preview
    val Chai = Color(0xFFD9A15A) // the chai-cup timer
    val Ov = Color(0xFFF0BE5E) // overlays drawn on the camera view
}

/** Camera screens stay dark whatever the phone's setting: the picture is the light source. */
@Composable
fun DarkWhileShown() {
    DisposableEffect(Unit) {
        AndaazColors.forcedDark++
        onDispose { AndaazColors.forcedDark-- }
    }
}

@OptIn(ExperimentalTextApi::class)
private fun figtree(weight: FontWeight) =
    Font(R.font.figtree, weight, variationSettings = FontVariation.Settings(FontVariation.weight(weight.weight)))

// One typeface, upright everywhere; weight and size carry the hierarchy.
private val Figtree = FontFamily(
    figtree(FontWeight.Normal), figtree(FontWeight.Medium), figtree(FontWeight.SemiBold), figtree(FontWeight.Bold),
)

// Large sizes throughout: mom's side is read at arm's length, often with wet hands.
private fun TextStyle.wrapWell() = copy(lineBreak = LineBreak.Paragraph, hyphens = Hyphens.Auto)

private val Type = Typography(
    displaySmall = TextStyle(fontFamily = Figtree, fontSize = 34.sp, lineHeight = 40.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.6).sp).wrapWell(),
    headlineMedium = TextStyle(fontFamily = Figtree, fontSize = 28.sp, lineHeight = 34.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.4).sp).wrapWell(),
    titleLarge = TextStyle(fontFamily = Figtree, fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.SemiBold).wrapWell(),
    titleMedium = TextStyle(fontFamily = Figtree, fontSize = 18.sp, lineHeight = 24.sp, fontWeight = FontWeight.SemiBold).wrapWell(),
    bodyLarge = TextStyle(fontFamily = Figtree, fontSize = 18.sp, lineHeight = 27.sp).wrapWell(),
    bodyMedium = TextStyle(fontFamily = Figtree, fontSize = 16.sp, lineHeight = 23.sp).wrapWell(),
    bodySmall = TextStyle(fontFamily = Figtree, fontSize = 14.sp, lineHeight = 20.sp).wrapWell(),
    labelLarge = TextStyle(fontFamily = Figtree, fontSize = 18.sp, lineHeight = 24.sp, fontWeight = FontWeight.Bold).wrapWell(),
    labelMedium = TextStyle(fontFamily = Figtree, fontSize = 15.sp, lineHeight = 20.sp, fontWeight = FontWeight.SemiBold).wrapWell(),
    labelSmall = TextStyle(fontFamily = Figtree, fontSize = 13.sp, lineHeight = 18.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.6.sp).wrapWell(),
)

@Composable
fun AndaazTheme(content: @Composable () -> Unit) {
    val system = isSystemInDarkTheme()
    SideEffect { AndaazColors.systemDark = system }
    val c = AndaazColors
    val scheme = if (c.dark) {
        darkColorScheme(primary = c.Pri, onPrimary = c.OnPri, secondary = c.OnChip, onSecondary = c.OnPri,
            background = c.Bg, onBackground = c.Text, surface = c.Bg, onSurface = c.Text, surfaceVariant = c.Surf,
            onSurfaceVariant = c.Sub, surfaceContainerHigh = c.Surf, outline = c.Line, error = c.Rec)
    } else {
        lightColorScheme(primary = c.Pri, onPrimary = c.OnPri, secondary = c.OnChip, onSecondary = c.OnPri,
            background = c.Bg, onBackground = c.Text, surface = c.Bg, onSurface = c.Text, surfaceVariant = c.Surf,
            onSurfaceVariant = c.Sub, surfaceContainerHigh = c.Surf, outline = c.Line, error = c.Rec)
    }
    val view = LocalView.current
    val dark = c.dark
    if (!view.isInEditMode) SideEffect {
        (view.context as? Activity)?.window?.let { w ->
            WindowCompat.getInsetsController(w, view).apply { isAppearanceLightStatusBars = !dark; isAppearanceLightNavigationBars = !dark }
        }
    }
    MaterialTheme(colorScheme = scheme, typography = Type, content = content)
}
