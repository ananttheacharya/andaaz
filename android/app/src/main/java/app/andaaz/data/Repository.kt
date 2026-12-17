package app.andaaz.data

import kotlinx.coroutines.flow.StateFlow
import java.io.File
import java.util.UUID

/** What a finished recording hands over (POST /captures, PATCH /captures/{id}, final_photo). */
data class CaptureDraft(
    val captureId: String = UUID.randomUUID().toString(),
    val video: File? = null,
    val prompts: List<PromptWindow> = emptyList(),
    val dishHint: String? = null,
    val servings: String? = null,
    val finalPhoto: File? = null,
    val sourceUrl: String? = null,     // a video link or recipe website instead of a recording
)

interface AndaazRepository {
    val recipes: StateFlow<List<Recipe>>
    fun recipe(id: String): Recipe?
    suspend fun submitCapture(draft: CaptureDraft)
    suspend fun answer(recipeId: String, questionId: String, transcript: String?, optionId: String?)
    suspend fun reportProblem(recipeId: String, transcript: String)
}
