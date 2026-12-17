package app.andaaz.data

/**
 * UI-side view of the Recipe Graph (schemas/recipe_graph.schema.json). Only what mom's screens show.
 * Mom only ever sees [Ingredient.saidAs]; ml and grams are for the learner side.
 */
data class Recipe(
    val id: String,
    val title: String,
    val titleNative: String?,
    val servings: Int?,
    val finalPhoto: String?,          // meta.final_photo (URL or asset); null shows a placeholder
    val ingredients: List<Ingredient>,
    val steps: List<Step>,
    val status: RecipeStatus,
    val openQuestions: List<FollowUpQuestion> = emptyList(),
)

enum class RecipeStatus { Processing, NeedsAnswers, Ready }

data class Ingredient(val id: String, val name: String, val saidAs: String?)

data class Step(val id: String, val instruction: String, val picture: String?)

/** open_questions[] with asked_during = follow_up. */
data class FollowUpQuestion(
    val id: String,
    val question: String,
    val questionNative: String?,
    val frame: String?,               // asset: sharpest frame near t
    val clip: String?,                // ±4 s clip, played when the picture is tapped
    val options: List<AnswerOption> = emptyList(),
)

data class AnswerOption(val id: String, val label: String, val picture: String?)

/** capture.question from the live protocol (P1). */
data class LiveQuestion(
    val id: String,
    val kind: Kind,
    val text: String,
    val textNative: String?,
    val eventTMs: Long,
) {
    enum class Kind { Quantity, Identity, ShowUtensil }
}

/** Sent back as capture.answer: prompt times let the pipeline cut the prompt out of the transcripts. */
data class PromptWindow(val questionId: String, val startMs: Long, val endMs: Long, val ignored: Boolean)
