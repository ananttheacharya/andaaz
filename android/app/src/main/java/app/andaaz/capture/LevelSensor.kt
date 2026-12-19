package app.andaaz.capture

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import kotlin.math.abs
import kotlin.math.atan2

/** Sideways tilt of an upright phone, and whether it has been still for the last half second. */
data class Level(val rollDeg: Float = 0f, val steady: Boolean = false, val available: Boolean = true) {
    /** A guide only: never used to block Start (docs/mom-ux.md). */
    val ok: Boolean get() = available && steady && abs(rollDeg) <= 4f
}

@Composable
fun rememberLevel(): State<Level> {
    val context = LocalContext.current
    val state = remember { mutableStateOf(Level()) }
    DisposableEffect(Unit) {
        val sm = context.getSystemService(Context.SENSOR_SERVICE) as SensorManager
        val sensor = sm.getDefaultSensor(Sensor.TYPE_GRAVITY) ?: sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        if (sensor == null) {
            state.value = Level(available = false)
            return@DisposableEffect onDispose { }
        }
        val window = ArrayDeque<Float>()
        val listener = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) {
                val roll = Math.toDegrees(atan2(e.values[0].toDouble(), e.values[1].toDouble())).toFloat()
                window.addLast(roll)
                while (window.size > 15) window.removeFirst()   // ~0.5 s at SENSOR_DELAY_UI
                val steady = window.size >= 10 && (window.max() - window.min()) < 1.5f
                state.value = Level(rollDeg = roll, steady = steady)
            }
            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
        }
        sm.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_UI)
        onDispose { sm.unregisterListener(listener) }
    }
    return state
}
