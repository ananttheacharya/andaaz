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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Restaurant
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.andaaz.R
import app.andaaz.data.Prefs
import app.andaaz.ui.components.Steam
import app.andaaz.ui.components.rajai
import app.andaaz.ui.theme.AndaazColors

/** First launch: which side this phone is for. Remembered, so mom lands straight on her recipes after this. */
@Composable
fun WelcomeScreen(onPick: (String) -> Unit) {
    Column(Modifier.fillMaxSize().rajai().padding(horizontal = 22.dp, vertical = 28.dp)) {
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.CenterStart) {
            Column {
                Steam(Modifier.size(width = 96.dp, height = 72.dp))
                Text(stringResource(R.string.app_name), color = AndaazColors.Text,
                    style = MaterialTheme.typography.displaySmall.copy(fontSize = 56.sp, lineHeight = 60.sp, fontWeight = FontWeight.Black, letterSpacing = (-1.5).sp))
                Spacer(Modifier.height(8.dp))
                Text(stringResource(R.string.welcome_sub), style = MaterialTheme.typography.titleMedium, color = AndaazColors.Sub)
            }
        }
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SideCard(stringResource(R.string.welcome_record), stringResource(R.string.welcome_record_sub), Icons.Filled.Videocam, AndaazColors.Rec) { onPick(Prefs.RECORD) }
            SideCard(stringResource(R.string.welcome_cook), stringResource(R.string.welcome_cook_sub), Icons.Filled.Restaurant, AndaazColors.Accent) { onPick(Prefs.COOK) }
        }
    }
}

@Composable
private fun SideCard(title: String, sub: String, icon: ImageVector, accent: Color, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 104.dp).clip(RoundedCornerShape(28.dp)).background(AndaazColors.Surf)
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 20.dp, vertical = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(56.dp).clip(CircleShape).background(accent.copy(alpha = 0.18f)), contentAlignment = Alignment.Center) {
            Icon(icon, contentDescription = null, tint = accent, modifier = Modifier.size(28.dp))
        }
        Spacer(Modifier.width(18.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleLarge, color = AndaazColors.Text)
            Spacer(Modifier.height(2.dp))
            Text(sub, style = MaterialTheme.typography.bodyMedium, color = AndaazColors.Sub)
        }
    }
}
