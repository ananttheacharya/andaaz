package app.andaaz.data

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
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
)

interface AndaazRepository {
    val recipes: StateFlow<List<Recipe>>
    fun recipe(id: String): Recipe?
    suspend fun submitCapture(draft: CaptureDraft)
    suspend fun answer(recipeId: String, questionId: String, transcript: String?, optionId: String?)
    suspend fun reportProblem(recipeId: String, transcript: String)
}

/**
 * In-memory stand-in until the REST API exists. Seeded with the chai recipe that
 * run_capture_pipeline produces for eval/fixtures/chai_hinglish.json.
 */
class FakeRepository : AndaazRepository {
    private val state = MutableStateFlow(listOf(chai()))
    override val recipes: StateFlow<List<Recipe>> = state.asStateFlow()

    override fun recipe(id: String) = state.value.firstOrNull { it.id == id }

    override suspend fun submitCapture(draft: CaptureDraft) {
        val title = draft.dishHint?.takeIf { it.isNotBlank() } ?: "New recipe"
        state.update {
            listOf(
                Recipe(
                    id = draft.captureId, title = title, titleNative = null, servings = null,
                    finalPhoto = draft.finalPhoto?.toURI()?.toString(), ingredients = emptyList(),
                    steps = emptyList(), status = RecipeStatus.Processing,
                ),
            ) + it
        }
    }

    override suspend fun answer(recipeId: String, questionId: String, transcript: String?, optionId: String?) {
        state.update { list ->
            list.map { r ->
                if (r.id != recipeId) r else {
                    val left = r.openQuestions.filterNot { it.id == questionId }
                    r.copy(openQuestions = left, status = if (left.isEmpty()) RecipeStatus.Ready else r.status)
                }
            }
        }
    }

    override suspend fun reportProblem(recipeId: String, transcript: String) = Unit

    private fun chai() = Recipe(
        id = "masala_chai",
        title = "Masala chai",
        titleNative = "मसाला चाय",
        servings = 2,
        finalPhoto = null,
        ingredients = listOf(
            Ingredient("water", "Water", "ek cup paani"),
            Ingredient("ginger", "Ginger", "ek inch adrak"),
            Ingredient("cardamom", "Green cardamom", "do elaichi"),
            Ingredient("cloves", "Cloves", "do laung"),
            Ingredient("tea", "Tea leaves", "dedh chamach chai patti"),
            Ingredient("sugar", "Sugar", "do chammach cheeni"),
            Ingredient("milk", "Milk", "utna hi doodh"),
        ),
        steps = listOf(
            Step("s1", "Put water on high heat with crushed ginger.", null),
            Step("s2", "Add cardamom and cloves.", null),
            Step("s3", "Add tea leaves and sugar.", null),
            Step("s4", "Add milk and boil until it turns darker.", null),
            Step("s5", "Strain into cups.", null),
        ),
        status = RecipeStatus.NeedsAnswers,
        openQuestions = listOf(
            FollowUpQuestion(
                id = "q_sugar",
                question = "You said 'do chammach cheeni'. Was that a small spoon or a big spoon?",
                questionNative = "आपने कहा 'दो चम्मच चीनी'। छोटा चम्मच था या बड़ा?",
                frame = null, clip = null,
                options = listOf(
                    AnswerOption("tsp", "छोटा चम्मच", null),
                    AnswerOption("tbsp", "बड़ा चम्मच", null),
                ),
            ),
            FollowUpQuestion(
                id = "q_tea",
                question = "You said 'dedh chamach chai patti'. Which spoon was it?",
                questionNative = "आपने कहा 'डेढ़ चम्मच चाय पत्ती'। कौन सा चम्मच था?",
                frame = null, clip = null,
            ),
        ),
    )
}
