package app.andaaz.data

import android.content.Context

/** Tiny local settings: which side this phone opens on, and heads-up tips become skippable after three recordings. */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("andaaz", Context.MODE_PRIVATE)

    val recordingsDone: Int get() = sp.getInt(KEY_RECORDINGS, 0)
    val canSkipTips: Boolean get() = recordingsDone >= 3

    /** [RECORD] (mom's side) or [COOK] (the learner's); null until picked on the welcome screen. */
    var side: String?
        get() = sp.getString(KEY_SIDE, null)
        set(v) = sp.edit().putString(KEY_SIDE, v).apply()

    fun onRecordingFinished() = sp.edit().putInt(KEY_RECORDINGS, recordingsDone + 1).apply()

    companion object {
        const val RECORD = "record"
        const val COOK = "cook"
        private const val KEY_RECORDINGS = "recordings_done"
        private const val KEY_SIDE = "side"
    }
}
