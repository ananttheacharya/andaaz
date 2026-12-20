package app.andaaz.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.ArrowForward
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.andaaz.R
import app.andaaz.data.Prefs
import app.andaaz.ui.components.CircleButton
import app.andaaz.ui.components.Eyebrow
import app.andaaz.ui.components.HeroArt
import app.andaaz.ui.components.Pill
import app.andaaz.ui.theme.AndaazColors

/**
 * First launch, as on the design canvas: the welcome (kadhai, "Ghar ka swaad, ab door nahi."), then
 * "Who's in the kitchen?" picks this phone's side. Remembered, so later launches go straight home.
 */
@Composable
fun WelcomeScreen(onPick: (String) -> Unit) {
    var choosing by rememberSaveable { mutableStateOf(false) }
    if (choosing) {
        BackHandler { choosing = false }
        RoleScreen(onBack = { choosing = false }, onPick = onPick)
    } else {
        Intro(onStart = { choosing = true })
    }
}

@Composable
private fun Intro(onStart: () -> Unit) {
    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).padding(start = 28.dp, end = 28.dp, top = 24.dp, bottom = 28.dp)) {
        Logo()
        HeroArt(Modifier.fillMaxWidth().padding(top = 12.dp).height(300.dp))
        Spacer(Modifier.height(8.dp))
        Eyebrow(stringResource(R.string.welcome_eyebrow))
        Spacer(Modifier.height(10.dp))
        Text(
            buildAnnotatedString {
                append(stringResource(R.string.welcome_title_a))
                withStyle(SpanStyle(color = AndaazColors.Accent)) { append(stringResource(R.string.welcome_title_b)) }
            },
            color = AndaazColors.Text,
            style = MaterialTheme.typography.displaySmall.copy(fontSize = 40.sp, lineHeight = 44.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-1).sp),
        )
        Spacer(Modifier.height(14.dp))
        Text(stringResource(R.string.welcome_body), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
        Spacer(Modifier.weight(1f))
        Pill(stringResource(R.string.get_started), onClick = onStart, modifier = Modifier.fillMaxWidth(),
            trailing = Icons.AutoMirrored.Filled.ArrowForward)
    }
}

/** The wordmark: a small kadhai mark and "andaaz". */
@Composable
fun Logo(modifier: Modifier = Modifier) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        Image(painterResource(R.drawable.ic_mark), null, modifier = Modifier.size(26.dp))
        Spacer(Modifier.width(8.dp))
        Text("andaaz", color = AndaazColors.Text,
            style = MaterialTheme.typography.titleLarge.copy(fontSize = 26.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.5).sp))
    }
}

@Composable
private fun RoleScreen(onBack: () -> Unit, onPick: (String) -> Unit) {
    var role by rememberSaveable { mutableStateOf(Prefs.COOK) }
    Column(Modifier.fillMaxSize().background(AndaazColors.Bg).padding(start = 24.dp, end = 24.dp, top = 24.dp, bottom = 28.dp)) {
        CircleButton(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), onBack)
        Spacer(Modifier.height(28.dp))
        Text(
            buildAnnotatedString {
                append(stringResource(R.string.role_title_a))
                withStyle(SpanStyle(color = AndaazColors.Accent)) { append(stringResource(R.string.role_title_b)) }
            },
            color = AndaazColors.Text,
            style = MaterialTheme.typography.displaySmall.copy(fontSize = 36.sp, lineHeight = 40.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-1).sp),
        )
        Spacer(Modifier.height(8.dp))
        Text(stringResource(R.string.role_body), style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
        Spacer(Modifier.height(22.dp))
        Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
            RoleCard(R.drawable.art_dish_chai, stringResource(R.string.role_cook), stringResource(R.string.role_cook_sub), role == Prefs.COOK) { role = Prefs.COOK }
            RoleCard(R.drawable.art_dish_paratha, stringResource(R.string.role_record), stringResource(R.string.role_record_sub), role == Prefs.RECORD) { role = Prefs.RECORD }
        }
        Spacer(Modifier.weight(1f))
        Pill(stringResource(R.string.continue_), onClick = { onPick(role) }, modifier = Modifier.fillMaxWidth(),
            trailing = Icons.AutoMirrored.Filled.ArrowForward)
    }
}

@Composable
private fun RoleCard(art: Int, title: String, sub: String, selected: Boolean, onClick: () -> Unit) {
    val shape = RoundedCornerShape(24.dp)
    Row(
        Modifier.fillMaxWidth().clip(shape).background(if (selected) AndaazColors.Surf else AndaazColors.Bg)
            .border(2.dp, if (selected) AndaazColors.Pri else AndaazColors.Line, shape)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick).padding(16.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(92.dp).clip(RoundedCornerShape(20.dp)).background(AndaazColors.Chip), contentAlignment = Alignment.Center) {
            Image(painterResource(art), null, modifier = Modifier.size(84.dp))
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleLarge.copy(fontSize = 21.sp), color = AndaazColors.Text)
            Spacer(Modifier.height(4.dp))
            Text(sub, style = MaterialTheme.typography.bodySmall, color = AndaazColors.Sub)
        }
        Spacer(Modifier.width(10.dp))
        Box(
            Modifier.size(24.dp).clip(CircleShape).background(if (selected) AndaazColors.Pri else AndaazColors.Bg)
                .border(2.dp, if (selected) AndaazColors.Pri else AndaazColors.Line, CircleShape),
            contentAlignment = Alignment.Center,
        ) { if (selected) Icon(Icons.Filled.Check, null, tint = AndaazColors.OnPri, modifier = Modifier.size(14.dp)) }
    }
}
