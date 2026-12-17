package app.andaaz.data

import android.content.Context

/** Tiny local settings: heads-up tips become skippable after three recordings. */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("andaaz", Context.MODE_PRIVATE)

    val recordingsDone: Int get() = sp.getInt(KEY_RECORDINGS, 0)
    val canSkipTips: Boolean get() = recordingsDone >= 3

    fun onRecordingFinished() = sp.edit().putInt(KEY_RECORDINGS, recordingsDone + 1).apply()

    private companion object { const val KEY_RECORDINGS = "recordings_done" }
}
