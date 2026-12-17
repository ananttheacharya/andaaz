package app.andaaz.data

import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * REST client for tools/api.py. A finished capture is first written to [pending] on the phone and
 * only removed once the server has it, so a recording survives no network or an app restart.
 */
class HttpRepository(private val base: String, filesDir: File) : AndaazRepository {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val pending = File(filesDir, "pending").apply { mkdirs() }
    private val syncLock = Mutex()
    private val state = MutableStateFlow(placeholders())
    override val recipes: StateFlow<List<Recipe>> = state.asStateFlow()

    init {
        // shortcut: polls every 5 s while the app is open; switch to a push notification later.
        scope.launch { while (true) { sync(); delay(5_000) } }
    }

    override fun recipe(id: String) = state.value.firstOrNull { it.id == id }

    override suspend fun submitCapture(draft: CaptureDraft) {
        val job = JSONObject()
            .put("capture_id", draft.captureId)
            .put("video", draft.video?.path)
            .put("photo", draft.finalPhoto?.path)
            .put("dish_hint", draft.dishHint)
            .put("servings", draft.servings)
            .put("source_url", draft.sourceUrl)
            .put("prompts", JSONArray(draft.prompts.map {
                JSONObject().put("question_id", it.questionId).put("prompt_t_ms", it.startMs)
                    .put("prompt_end_t_ms", it.endMs).put("ignored", it.ignored)
            }))
        withContext(Dispatchers.IO) { File(pending, "${job.getString("capture_id")}.json").writeText(job.toString()) }
        state.value = placeholders() + state.value.filterNot { isPending(it.id) }
        scope.launch { sync() }
    }

    override suspend fun answer(recipeId: String, questionId: String, transcript: String?, optionId: String?) {
        val text = transcript?.takeIf { it.isNotBlank() } ?: optionId ?: return
        val body = JSONObject().put("answers", JSONArray().put(JSONObject().put("question_id", questionId).put("text", text)))
        try {
            val updated = withContext(Dispatchers.IO) { JSONObject(call("POST", "/recipes/$recipeId/answers", body.toString())) }.toRecipe()
            state.value = state.value.map { if (it.id == recipeId) updated else it }
        } catch (e: IOException) {
            // shortcut: an answer given offline is dropped; the question stays open and is asked again.
            Log.w(TAG, "answer not sent", e)
        }
    }

    // shortcut: no API for "something is wrong" yet; it needs an open question to patch.
    override suspend fun reportProblem(recipeId: String, transcript: String) = Unit

    private suspend fun sync() = syncLock.withLock {
        pending.listFiles { f -> f.extension == "json" }?.forEach { upload(it) }
        try {
            val server = JSONArray(call("GET", "/recipes")).objects().map { it.toRecipe() }
            state.value = placeholders().filterNot { p -> server.any { it.id == p.id } } + server
        } catch (e: IOException) {
            Log.w(TAG, "server unreachable", e)
            state.value = placeholders() + state.value.filterNot { isPending(it.id) }
        }
    }

    private fun upload(jobFile: File) {
        val job = JSONObject(jobFile.readText())
        val id = job.getString("capture_id")
        val video = job.str("video")?.let(::File)
        val photo = job.str("photo")?.let(::File)
        try {
            call("POST", "/captures", JSONObject(job.toString()).apply { remove("video"); remove("photo") }.toString())
            if (video != null && video.exists()) call("POST", "/captures/$id/video", file = video)
            if (photo != null && photo.exists()) call("POST", "/captures/$id/final_photo", file = photo)
            call("POST", "/captures/$id/start", "{}")
            jobFile.delete()
            video?.delete()
            photo?.delete()
        } catch (e: IOException) {
            Log.w(TAG, "upload of $id failed, will retry", e)
        }
    }

    private fun isPending(id: String) = File(pending, "$id.json").exists()

    private fun placeholders() = (pending.listFiles { f -> f.extension == "json" } ?: emptyArray()).map {
        val job = JSONObject(it.readText())
        Recipe(
            id = job.getString("capture_id"), title = job.str("dish_hint") ?: "New recipe", titleNative = null,
            servings = null, finalPhoto = job.str("photo")?.let { p -> File(p).toURI().toString() },
            ingredients = emptyList(), steps = emptyList(), status = RecipeStatus.Processing,
        )
    }

    private fun call(method: String, path: String, json: String? = null, file: File? = null): String {
        val conn = URL(base + path).openConnection() as HttpURLConnection
        try {
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 60_000
            if (json != null || file != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", if (file != null) "application/octet-stream" else "application/json")
                if (file != null) conn.setFixedLengthStreamingMode(file.length())
                conn.outputStream.use { out -> if (file != null) file.inputStream().use { it.copyTo(out) } else out.write(json!!.toByteArray()) }
            }
            if (conn.responseCode !in 200..299) throw IOException("$method $path -> HTTP ${conn.responseCode}")
            return conn.inputStream.bufferedReader().use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    /** Server summary {id, status, final_photo, graph} -> what mom's screens show. */
    private fun JSONObject.toRecipe(): Recipe {
        val id = getString("id")
        val photo = str("final_photo")?.let { base + it }
        // A failed capture shows as still processing: mom never sees errors (docs/mom-ux.md).
        val g = optJSONObject("graph")
            ?: return Recipe(id, str("dish_hint") ?: "New recipe", null, null, photo, emptyList(), emptyList(), RecipeStatus.Processing)
        val meta = g.getJSONObject("meta")
        val questions = g.optJSONArray("open_questions").objects()
            .filter { it.optString("status") == "open" }
            .sortedBy { it.optInt("priority", 5) }
            .take(3) // mom gets at most 3 follow-up questions (docs/mom-ux.md)
            .map { FollowUpQuestion(it.getString("id"), it.getString("question"), it.str("question_native"), null, null) }
        return Recipe(
            id = id, title = meta.getString("title"), titleNative = meta.str("title_native"),
            servings = meta.optDouble("servings_base").takeIf { !it.isNaN() }?.toInt(), finalPhoto = photo,
            ingredients = g.getJSONArray("ingredients").objects().map { Ingredient(it.getString("id"), it.getString("name"), it.str("said_as")) },
            steps = g.getJSONArray("steps").objects().map { Step(it.getString("id"), it.getString("instruction"), null) },
            status = if (questions.isEmpty()) RecipeStatus.Ready else RecipeStatus.NeedsAnswers,
            openQuestions = questions,
        )
    }

    private companion object {
        const val TAG = "HttpRepository"
        fun JSONArray?.objects() = if (this == null) emptyList() else List(length()) { getJSONObject(it) }
        fun JSONObject.str(key: String): String? = if (isNull(key)) null else optString(key)
    }
}
