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
    val page: File? = null,            // the recipe page as the in-app browser showed it (HTML)
)

interface AndaazRepository {
    val recipes: StateFlow<List<Recipe>>
    fun recipe(id: String): Recipe?
    /** Classic mode: the recipe scaled to [servings] by the server's autoscaler; null when offline. */
    suspend fun scaled(id: String, servings: Int): Recipe?
    suspend fun submitCapture(draft: CaptureDraft)
    suspend fun answer(recipeId: String, questionId: String, transcript: String?, optionId: String?)
    /** Polly (Kajal) audio for the recipe's lines: "step:<id>" / "question:<id>" -> mp3 URL. Empty when voice is off or offline. */
    suspend fun voiceLines(id: String, servings: Int?): Map<String, String> = emptyMap()
    /** The recipe's share link (owner only); null when offline or not allowed. docs/share-links.md */
    suspend fun share(id: String): String? = null
    /** Turn the recipe's link off (owner only); people who already opened it keep the recipe. False when offline. */
    suspend fun stopSharing(id: String): Boolean = false

    /** Blocking. The signed-in user's Cognito ID token (refreshed when needed); null when sign-in is off. */
    fun idToken(): String? = null
    /** The signed-in account's email, for the profile; null when there is no sign-in. */
    fun account(): String? = null
    /** True when there is a signed-in account to sign out of. */
    fun signedIn(): Boolean = false
    fun signOut() {}
    /** Join a recipe someone shared, from the token in its /r/<token> link. */
    suspend fun accept(token: String): AcceptResult = AcceptResult.Offline
}

sealed interface AcceptResult {
    data class Opened(val recipeId: String) : AcceptResult
    data object TurnedOff : AcceptResult // 410: the owner stopped sharing
    data object NotFound : AcceptResult  // 404: no such link
    data object Offline : AcceptResult   // network or server trouble: try again later
}
