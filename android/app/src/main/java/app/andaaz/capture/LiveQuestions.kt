package app.andaaz.capture

import app.andaaz.data.LiveQuestion
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow

/**
 * Source of capture.question messages while mom records (P1, docs/mom-ux.md).
 * The real one is the capture-mode WebSocket session; until then [DemoLiveQuestions] asks one
 * scripted question so the UI can be tried in a kitchen.
 */
interface LiveQuestionSource {
    fun questions(recordingTimeMs: () -> Long): Flow<LiveQuestion>
}

object NoLiveQuestions : LiveQuestionSource {
    override fun questions(recordingTimeMs: () -> Long): Flow<LiveQuestion> = flow { }
}

class DemoLiveQuestions(private val firstAfterMs: Long = 25_000) : LiveQuestionSource {
    override fun questions(recordingTimeMs: () -> Long): Flow<LiveQuestion> = flow {
        delay(firstAfterMs)
        emit(
            LiveQuestion(
                id = "demo_q1",
                kind = LiveQuestion.Kind.Quantity,
                text = "How much did you add just now?",
                textNative = "ये आपने कितना डाला?",
                eventTMs = recordingTimeMs(),
            ),
        )
    }
}
