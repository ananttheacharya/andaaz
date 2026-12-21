package app.andaaz.data

/**
 * UI-side view of the Recipe Graph (schemas/recipe_graph.schema.json).
 * Mom only ever sees [Ingredient.saidAs]; [Ingredient.amount] (ml, g) and the step timing/checks are for the learner side.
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
    val video: String? = null,        // mom's full recording; steps play their t range of it as "mom's clip"
    val stage: String? = null,        // while Processing: uploading | preparing | listening | writing | voicing (server may omit)
    val role: String = "owner",       // "shared": someone else's recipe, shared by link; can cook, can't change or re-share
)

enum class RecipeStatus { Processing, NeedsAnswers, Ready }

data class Ingredient(val id: String, val name: String, val saidAs: String?, val amount: String? = null)

/** steps[]: the learner's live mode runs on duration, heat, done_when and the compiled checks. */
data class Step(
    val id: String,
    val instruction: String,
    val picture: String?,
    val title: String? = null,
    val momQuote: String? = null,
    val startS: Double? = null,       // t.start/t.end in mom's video
    val endS: Double? = null,
    val expectedS: Double? = null,    // duration.expected_s
    val maxS: Double? = null,         // duration.range_s[1]
    val heat: String? = null,         // off | low | medium | high | variable
    val doneVisual: List<String> = emptyList(),
    val checks: List<Check> = emptyList(),
    val needs: List<StepNeed> = emptyList(), // steps[].inputs: what this step uses, shown when the step comes up
)

/** One ingredient a step uses and how much of it, for this step only ("half the ghee" shows half). */
data class StepNeed(val ingredientId: String, val name: String, val amount: String?)

/**
 * steps[].checks[] (andaaz_orchestrator.checks_compiler): portion | cut_size | doneness | order | timing | heat | safety.
 * The numeric target and tolerance feed the camera checks (app.andaaz.vision): a portion's ml/g, mom's
 * done colour (L*a*b*) with its ΔE00 tolerance, a relative tolerance.
 */
data class Check(
    val id: String,
    val kind: String,
    val severity: String,
    val ingredientId: String?,
    val amount: String?,
    val targetMl: Double? = null,
    val targetG: Double? = null,
    val colorRefLab: List<Double>? = null,
    val deltaE: Double? = null,
    val rel: Double? = null,
)

/** open_questions[] with asked_during = follow_up. */
data class FollowUpQuestion(
    val id: String,
    val question: String,
    val questionNative: String?,
    val frame: String?,               // asset: sharpest frame near t
    val clip: String?,                // ±4 s clip, played when the picture is tapped
    val options: List<AnswerOption> = emptyList(),
    val t: Double? = null,            // seconds into [clip] (mom's video) the question is about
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
