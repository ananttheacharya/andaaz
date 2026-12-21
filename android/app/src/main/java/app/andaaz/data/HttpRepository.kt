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
class HttpRepository(private val base: String, filesDir: File, private val auth: Session? = null, poll: Boolean = true) : AndaazRepository {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val pending = File(filesDir, "pending").apply { mkdirs() }
    // shortcut: uploaded videos are kept forever so questions and clips play from the phone; prune them if storage matters.
    private val videos = File(filesDir, "videos").apply { mkdirs() }
    private val syncLock = Mutex()
    private val state = MutableStateFlow<List<Recipe>>(emptyList()) // the first sync fills it, off the main thread
    override val recipes: StateFlow<List<Recipe>> = state.asStateFlow()

    init {
        // However the account ends, the next one must not see its recipes or queued captures.
        auth?.onSignOut = { synchronized(this) { state.value = emptyList() } }
        // shortcut: polls every 5 s while the app is open; switch to a push notification later.
        if (poll) scope.launch { while (true) { sync(); delay(5_000) } }
    }

    /** The account this phone's queue and list belong to: "" with sign-in off, null when signed out. */
    private fun who(): String? = if (auth?.enabled != true) "" else claim(auth.storedToken(), "sub")

    override fun recipe(id: String) = state.value.firstOrNull { it.id == id }

    override suspend fun scaled(id: String, servings: Int): Recipe? = try {
        withContext(Dispatchers.IO) { JSONObject(call("GET", "/recipes/$id?servings=$servings")) }.toRecipe()
    } catch (e: IOException) {
        Log.w(TAG, "scaling offline", e)
        null
    }

    override suspend fun submitCapture(draft: CaptureDraft) {
        val job = JSONObject()
            .put("capture_id", draft.captureId)
            .put("video", draft.video?.path)
            .put("photo", draft.finalPhoto?.path)
            .put("dish_hint", draft.dishHint)
            .put("servings", draft.servings)
            .put("source_url", draft.sourceUrl)
            .put("page", draft.page?.path)
            .put("prompts", JSONArray(draft.prompts.map {
                JSONObject().put("question_id", it.questionId).put("prompt_t_ms", it.startMs)
                    .put("prompt_end_t_ms", it.endMs).put("ignored", it.ignored)
            }))
            .put("owner", who()) // only this account ever sees or uploads it
        withContext(Dispatchers.IO) {
            File(pending, "${job.getString("capture_id")}.json").writeText(job.toString())
            who()?.let { sub -> publish(sub) { placeholders(sub) + state.value.filterNot { isPending(it.id) } } }
        }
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

    override suspend fun voiceLines(id: String, servings: Int?): Map<String, String> = try {
        val q = servings?.let { "?servings=$it" }.orEmpty()
        val lines = withContext(Dispatchers.IO) { JSONObject(call("GET", "/recipes/$id/voice$q")) }.optJSONArray("lines").objects()
        lines.filter { it.str("audio_url") != null }
            .associate { "${it.getString("kind")}:${it.getString("ref")}" to base + it.getString("audio_url") }
    } catch (e: Exception) { // offline, older server without the route, or a bad reply: speak on-device
        Log.w(TAG, "no step voice", e)
        emptyMap()
    }

    // shortcut: no API for "something is wrong" yet; it needs an open question to patch.

    override fun idToken(): String? = auth?.idToken()
    override fun account(): String? = claim(auth?.storedToken(), "email")
    override fun signedIn(): Boolean = auth?.enabled == true && auth.storedToken() != null
    override fun signOut() { auth?.signOut() } // onSignOut empties the list

    override suspend fun stopSharing(id: String): Boolean = try {
        withContext(Dispatchers.IO) { call("DELETE", "/recipes/$id/share") }
        true
    } catch (e: IOException) {
        Log.w(TAG, "stop sharing $id failed", e)
        false
    }

    override suspend fun share(id: String): String? = try {
        withContext(Dispatchers.IO) { JSONObject(call("POST", "/recipes/$id/share", "{}")).getString("url") }
    } catch (e: IOException) {
        Log.w(TAG, "share of $id failed", e)
        null
    }

    override suspend fun accept(token: String): AcceptResult = try {
        val id = withContext(Dispatchers.IO) { JSONObject(call("POST", "/shares/$token/accept", "{}")).getString("id") }
        withContext(Dispatchers.IO) { sync() } // the recipe now belongs in this person's list (off the main thread: a link can cold-start the app here)
        AcceptResult.Opened(id)
    } catch (e: HttpStatusException) {
        when (e.code) { 410 -> AcceptResult.TurnedOff; 404 -> AcceptResult.NotFound; else -> AcceptResult.Offline }
    } catch (e: IOException) {
        Log.w(TAG, "accept failed", e)
        AcceptResult.Offline
    }

    internal suspend fun sync() = syncLock.withLock {
        val sub = who() ?: return@withLock // signed out: nothing to send, nothing to show
        jobs(sub).forEach { (file, job) -> upload(file, job, sub) }
        try {
            val server = JSONArray(call("GET", "/recipes", owner = sub)).objects().map { it.toRecipe() }
            publish(sub) { placeholders(sub).filterNot { p -> server.any { it.id == p.id } } + server }
        } catch (e: IOException) {
            Log.w(TAG, "server unreachable", e)
            publish(sub) { placeholders(sub) + state.value.filterNot { isPending(it.id) } }
        }
    }

    /** Show a sync's result only if its account is still the one signed in: one started before a sign-out must not bring it back. */
    private fun publish(sub: String, list: () -> List<Recipe>) = synchronized(this) { if (who() == sub) state.value = list() }

    /**
     * This account's queued captures. Another account's (and, with sign-in on, an old one with no owner) stay on
     * the phone untouched until their account signs in. A file that will not parse is skipped, never fatal.
     */
    private fun jobs(sub: String): List<Pair<File, JSONObject>> =
        (pending.listFiles { f -> f.extension == "json" } ?: emptyArray()).mapNotNull { f ->
            try {
                JSONObject(f.readText()).takeIf { it.optString("owner", "") == sub && it.has("capture_id") }?.let { f to it }
            } catch (e: Exception) {
                Log.w(TAG, "skipping unreadable ${f.name}", e)
                null
            }
        }

    private fun upload(jobFile: File, job: JSONObject, sub: String) {
        val id = job.getString("capture_id")
        val video = job.str("video")?.let(::File)
        val photo = job.str("photo")?.let(::File)
        val page = job.str("page")?.let(::File)
        try {
            val meta = JSONObject(job.toString()).apply { remove("video"); remove("photo"); remove("page"); remove("owner") }
            call("POST", "/captures", meta.toString(), owner = sub)
            if (video != null && video.exists()) call("POST", "/captures/$id/video", file = video, owner = sub)
            if (page != null && page.exists()) call("POST", "/captures/$id/page", file = page, owner = sub)
            if (photo != null && photo.exists()) call("POST", "/captures/$id/final_photo", file = photo, owner = sub)
            call("POST", "/captures/$id/start", "{}", owner = sub)
            jobFile.delete()
            video?.takeIf { it.exists() }?.let { v ->
                val kept = File(videos, "$id.mp4")
                if (!v.renameTo(kept)) { v.copyTo(kept, overwrite = true); v.delete() }
            }
            photo?.delete()
            page?.delete()
        } catch (e: IOException) {
            Log.w(TAG, "upload of $id failed, will retry", e)
        }
    }

    private fun isPending(id: String) = File(pending, "$id.json").exists()

    private fun placeholders(sub: String) = jobs(sub).map { (_, job) ->
        Recipe(
            id = job.getString("capture_id"), title = job.str("dish_hint") ?: "New recipe", titleNative = null,
            servings = null, finalPhoto = job.str("photo")?.let { p -> File(p).toURI().toString() },
            ingredients = emptyList(), steps = emptyList(), status = RecipeStatus.Processing, stage = "uploading",
        )
    }

    /** [owner]: the account this call is for; it fails rather than go out with another account's token. */
    private fun call(method: String, path: String, json: String? = null, file: File? = null, owner: String? = null): String {
        val token = auth?.idToken()
        if (owner != null && auth?.enabled == true && claim(token, "sub") != owner) throw IOException("not signed in as this account")
        val conn = URL(base + path).openConnection() as HttpURLConnection
        try {
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 60_000
            token?.let { conn.setRequestProperty("Authorization", "Bearer $it") }
            if (json != null || file != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", if (file != null) "application/octet-stream" else "application/json")
                if (file != null) conn.setFixedLengthStreamingMode(file.length())
                conn.outputStream.use { out -> if (file != null) file.inputStream().use { it.copyTo(out) } else out.write(json!!.toByteArray()) }
            }
            if (conn.responseCode == 401) auth?.signOut() // back to the sign-in screen (onSignOut empties the list); pending uploads wait
            if (conn.responseCode !in 200..299) throw HttpStatusException(conn.responseCode, "$method $path -> HTTP ${conn.responseCode}")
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
            ?: return Recipe(id, str("dish_hint") ?: "New recipe", null, null, photo, emptyList(), emptyList(), RecipeStatus.Processing,
                stage = if (has("stage")) str("stage") else null)
        val meta = g.getJSONObject("meta")
        // Mom's own copy on this phone first; the server's copy only when this phone didn't upload it.
        val videoUrl = File(videos, "$id.mp4").takeIf { it.exists() }?.path ?: str("video")?.let { base + it }
        val questions = g.optJSONArray("open_questions").objects()
            .filter { it.optString("status") == "open" }
            .sortedBy { it.optInt("priority", 5) }
            .take(3) // mom gets at most 3 follow-up questions (docs/mom-ux.md)
            // No frame asset from the server yet: the question screen pulls the frame at t from mom's video.
            .map { FollowUpQuestion(it.getString("id"), it.getString("question"), it.str("question_native"), null, videoUrl, t = it.num("t")) }
        val ingredients = g.getJSONArray("ingredients").objects()
        val byId = ingredients.associateBy { it.getString("id") }
        return Recipe(
            id = id, title = meta.getString("title"), titleNative = meta.str("title_native"),
            servings = meta.optDouble("servings_base").takeIf { !it.isNaN() }?.toInt(), finalPhoto = photo,
            ingredients = ingredients.map {
                Ingredient(it.getString("id"), it.getString("name"), it.str("said_as"), amount(it.getJSONObject("quantity")))
            },
            steps = g.getJSONArray("steps").objects().map { it.toStep(byId) },
            status = if (questions.isEmpty()) RecipeStatus.Ready else RecipeStatus.NeedsAnswers,
            openQuestions = questions,
            video = videoUrl,
            role = optString("role", "owner"),
        )
    }

    private fun JSONObject.toStep(ingredients: Map<String, JSONObject>): Step {
        val t = optJSONObject("t")
        val dur = optJSONObject("duration")
        // Inputs that are other steps' results (not ingredients) are left out: the step text already says them.
        val needs = optJSONArray("inputs").objects().mapNotNull { input ->
            val ing = ingredients[input.optString("ref")] ?: return@mapNotNull null
            val share = input.num("amount_fraction") ?: 1.0
            StepNeed(ing.getString("id"), ing.getString("name"), amount(scaled(ing.getJSONObject("quantity"), share)))
        }.distinctBy { it.ingredientId }
        return Step(
            id = getString("id"), instruction = getString("instruction"), picture = null,
            title = str("title"), momQuote = str("mom_quote"),
            startS = t?.num("start"), endS = t?.num("end"),
            expectedS = dur?.num("expected_s"), maxS = dur?.optJSONArray("range_s")?.optDouble(1)?.takeIf { !it.isNaN() },
            heat = str("heat"),
            doneVisual = optJSONObject("done_when")?.optJSONArray("visual")?.let { a -> List(a.length()) { a.getString(it) } }.orEmpty(),
            checks = optJSONArray("checks").objects().map { c ->
                val target = c.optJSONObject("target")
                val tol = c.optJSONObject("tolerance")
                Check(
                    c.getString("id"), c.getString("kind"), c.getString("severity"), target?.str("ingredient"), target?.let(::amount),
                    targetMl = target?.num("ml"), targetG = target?.num("g"),
                    colorRefLab = target?.optJSONArray("color_ref_lab")?.let { a -> List(a.length()) { a.getDouble(it) } }?.takeIf { it.size == 3 },
                    deltaE = tol?.num("delta_e"), rel = tol?.num("rel"),
                )
            },
            needs = needs,
        )
    }

    private companion object {
        const val TAG = "HttpRepository"

        /** A quantity or check target for the learner: "960 ml", "3" (whole items), "4 g", or the display text. */
        fun amount(q: JSONObject): String? {
            if (q.optBoolean("to_taste")) return "to taste"
            val unit = q.str("unit")
            val ml = q.num("ml") ?: q.num("value")?.takeIf { unit == "ml" }
            val g = q.num("g") ?: q.num("value")?.takeIf { unit == "g" }
            val count = q.num("count")
            return when {
                ml != null -> "${fmt(kitchen(ml))} ml"
                count != null -> fmt(count) // "2" cloves, not "0.2 g"
                g != null -> "${fmt(kitchen(g))} g"
                q.num("value") != null && unit != null -> kitchenAmount(q.num("value")!!, unit)
                else -> q.str("display")
            }
        }

        /** [q] with its amounts multiplied by [share] (a step that uses half the ghee); to-taste stays as it is. */
        fun scaled(q: JSONObject, share: Double): JSONObject {
            if (share >= 0.999 || q.optBoolean("to_taste")) return q
            return JSONObject(q.toString()).apply {
                for (key in listOf("ml", "g", "count", "value")) q.num(key)?.let { put(key, it * share) }
            }
        }

        /** Kitchen precision for display only (checks keep the exact value): 5.4 -> 5.5, 63.2 -> 65, 349 -> 350. */
        fun kitchen(v: Double): Double = when {
            v < 1 -> v // a pinch stays "0.3 ml", never "0 ml"
            v < 10 -> Math.round(v * 2) / 2.0
            v < 100 -> Math.round(v / 5) * 5.0
            else -> Math.round(v / 10) * 10.0
        }

        fun fmt(v: Double): String = if (v < 10) "%.1f".format(java.util.Locale.ROOT, v).removeSuffix(".0") else Math.round(v).toString()
        fun JSONObject.num(key: String): Double? = if (has(key) && !isNull(key)) optDouble(key).takeIf { !it.isNaN() } else null
        fun JSONArray?.objects() = if (this == null) emptyList() else List(length()) { getJSONObject(it) }
        fun JSONObject.str(key: String): String? = if (isNull(key)) null else optString(key)
    }
}

private val SPOONS = setOf("tsp", "tbsp", "chammach")
private val VESSELS = setOf("cup", "katori", "glass", "karchi")
private val SPOON_SMALL = doubleArrayOf(0.125, 0.25, 0.5)
private val SPOON_MID = doubleArrayOf(0.5, 0.75, 1.0)
private val VESSEL_FRACTIONS = doubleArrayOf(0.0, 0.25, 1 / 3.0, 0.5, 2 / 3.0, 0.75, 1.0)
private val VESSEL_SMALL = doubleArrayOf(0.125, 0.25, 1 / 3.0, 0.5, 2 / 3.0, 0.75, 1.0)
private val HALVES = doubleArrayOf(0.0, 0.5, 1.0)
private val GLYPHS = mapOf(0.125 to "⅛", 0.25 to "¼", 1 / 3.0 to "⅓", 0.5 to "½", 2 / 3.0 to "⅔", 0.75 to "¾")

/** Closest candidate; ties go to the larger one. */
private fun nearest(v: Double, c: DoubleArray) = c.minWith(compareBy<Double>({ Math.abs(it - v) }, { -it }))
private fun snap(v: Double, f: DoubleArray) = Math.floor(v).let { it + nearest(v - it, f) }

private fun mixed(v: Double): String {
    val whole = Math.floor(v + 1e-9).toLong()
    val frac = v - whole
    if (frac < 1e-9) return whole.toString()
    val glyph = GLYPHS.entries.first { Math.abs(it.key - frac) < 1e-6 }.value
    return if (whole == 0L) glyph else "$whole$glyph"
}

private fun roundSpoon(value: Double) = when {
    value < 0.5 -> nearest(value, SPOON_SMALL)
    value < 1 -> nearest(value, SPOON_MID)
    value < 6 -> snap(value, HALVES)
    else -> Math.round(value).toDouble()
}

private fun roundVessel(value: Double) = when {
    value < 1 -> nearest(value, if (value < 0.1875) VESSEL_SMALL else VESSEL_FRACTIONS.copyOfRange(1, VESSEL_FRACTIONS.size))
    value < 4 -> snap(value, VESSEL_FRACTIONS)
    value < 10 -> snap(value, HALVES)
    else -> Math.round(value).toDouble()
}

/**
 * A spoon or cup amount the way a cook reads it ("1½ tsp", "¾ cup", "a pinch", never "0.234 tsp"),
 * with a big spoon count stepped up to what she would reach for ("40 tbsp" -> "2½ cups"; 12 tsp = 4 tbsp,
 * 16 tbsp = 1 cup exactly; chammach has no exact ratio, so it stays). Mirrors the server's
 * round_kitchen_qty + promote_spoon_unit (services/common/.../scaler.py) so the ingredient list and the
 * step text say the same thing; other units ("piece", "package") keep one decimal.
 */
internal fun kitchenAmount(value: Double, unit: String): String {
    val u = unit.lowercase()
    if (value <= 0) return "0 $unit"
    if (u == "tsp" && value >= 12) return kitchenAmount(roundSpoon(value / 3), "tbsp")
    if (u == "tbsp" && value >= 16) return kitchenAmount(value / 16, "cup")
    if (u in SPOONS) {
        if (u == "tsp" && value < 0.09375) return "a pinch"
        return "${mixed(roundSpoon(value))} $unit"
    }
    if (u in VESSELS) {
        val r = roundVessel(value)
        return "${mixed(r)} ${if (u == "cup" && r > 1) "cups" else unit}"
    }
    return "${if (value < 10) "%.1f".format(java.util.Locale.ROOT, value).removeSuffix(".0") else Math.round(value)} $unit"
}

/** A non-2xx reply; [code] lets callers tell "turned off" (410) from "not found" (404). */
class HttpStatusException(val code: Int, message: String) : IOException(message)
