package app.andaaz.data

import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.net.ServerSocket
import java.util.Base64
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Signing out and switching accounts on one phone: no recipe, queued capture or upload crosses over. */
class AccountSwitchTest {
    private fun jwt(claims: JSONObject) = "h." + Base64.getUrlEncoder().withoutPadding().encodeToString(claims.toString().toByteArray()) + ".sig"
    private fun tokenOf(sub: String) = jwt(JSONObject().put("sub", sub).put("email", "$sub@example.com"))

    private class FakeSession(var token: String?) : Session {
        override val enabled = true
        override var onSignOut: () -> Unit = {}
        override fun idToken() = token
        override fun storedToken() = token
        override fun signOut() { token = null; onSignOut() }
    }

    /** Requests seen as "METHOD path sub". GET /recipes answers with one recipe owned by the caller. */
    private val seen = Collections.synchronizedList(mutableListOf<String>())
    @Volatile private var failPosts = false
    @Volatile private var holdRecipes: CountDownLatch? = null
    private val gotRecipes = CountDownLatch(1)
    private lateinit var server: ServerSocket
    private lateinit var dir: File

    @Before
    fun start() {
        dir = File(InstrumentationRegistry.getInstrumentation().targetContext.cacheDir, "acct-${System.nanoTime()}").apply { mkdirs() }
        server = ServerSocket(0)
        thread(isDaemon = true) {
            while (!server.isClosed) {
                val s = runCatching { server.accept() }.getOrNull() ?: break
                thread(isDaemon = true) { s.use { serve(it) } }
            }
        }
    }

    private fun serve(s: java.net.Socket) {
        val input = s.getInputStream()
        val head = StringBuilder()
        while (!head.endsWith("\r\n\r\n")) head.append(input.read().takeIf { it >= 0 }?.toChar() ?: return)
        val lines = head.lines()
        val (method, path) = lines[0].split(" ")
        val length = lines.firstOrNull { it.startsWith("Content-Length:", true) }?.substringAfter(':')?.trim()?.toLong() ?: 0
        repeat(length.toInt()) { input.read() }
        val sub = lines.firstOrNull { it.startsWith("Authorization:", true) }?.substringAfter("Bearer ")?.trim()?.let { claim(it, "sub") }
        seen += "$method $path $sub"
        val body = if (method == "GET" && path == "/recipes") {
            gotRecipes.countDown()
            holdRecipes?.await(10, TimeUnit.SECONDS)
            JSONArray().put(JSONObject().put("id", "r-$sub").put("dish_hint", "$sub's dish")).toString()
        } else "{}"
        if (method == "POST" && failPosts) return s.getOutputStream().write("HTTP/1.1 500 Oops\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
        s.getOutputStream().write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.toByteArray().size}\r\nConnection: close\r\n\r\n$body".toByteArray())
    }

    @After
    fun stop() { server.close(); dir.deleteRecursively() }

    private fun repo(session: Session) = HttpRepository("http://127.0.0.1:${server.localPort}", dir, session, poll = false)
    private fun queue(id: String, owner: String?) =
        File(dir, "pending/$id.json").apply { parentFile!!.mkdirs(); writeText(JSONObject().put("capture_id", id).put("dish_hint", "dal").put("owner", owner).toString()) }
    private fun ids(r: HttpRepository) = r.recipes.value.map { it.id }.sorted()

    @Test
    fun signOutClearsTheListEvenWithQueuedCaptures() = runBlocking {
        queue("cap-a", "alice")
        val session = FakeSession(tokenOf("alice"))
        val r = repo(session)
        failPosts = true // the upload fails, so the capture stays queued and shown
        r.sync()
        assertEquals(listOf("cap-a", "r-alice"), ids(r))
        r.signOut()
        assertEquals(emptyList<String>(), ids(r))
        assertFalse(r.signedIn())
    }

    @Test
    fun aQueuedCaptureWaitsForItsOwnAccount() = runBlocking {
        val job = queue("cap-a", "alice")
        val session = FakeSession(null)
        val r = repo(session)
        r.sync() // signed out: nothing sent, nothing shown
        assertEquals(emptyList<String>(), seen.toList())
        assertEquals(emptyList<String>(), ids(r))

        session.token = tokenOf("bob")
        r.sync()
        assertEquals(listOf("GET /recipes bob"), seen.toList()) // bob's list only, alice's capture not uploaded
        assertEquals(listOf("r-bob"), ids(r))
        assertTrue(job.exists())

        r.signOut()
        session.token = tokenOf("alice")
        r.sync()
        assertTrue(seen.contains("POST /captures alice"))
        assertTrue(seen.contains("POST /captures/cap-a/start alice"))
        assertFalse(seen.any { it.contains("cap-a") && !it.endsWith("alice") && !it.startsWith("GET") })
        assertFalse(job.exists())
        assertEquals(listOf("r-alice"), ids(r))
    }

    @Test
    fun aSyncStartedBeforeSignOutDoesNotBringTheOldListBack() {
        val session = FakeSession(tokenOf("alice"))
        val r = repo(session)
        holdRecipes = CountDownLatch(1)
        val running = thread { runBlocking { r.sync() } }
        assertTrue(gotRecipes.await(10, TimeUnit.SECONDS)) // alice's GET /recipes is in flight
        r.signOut()
        session.token = tokenOf("bob")
        holdRecipes!!.countDown()
        running.join(10_000)
        assertEquals(emptyList<String>(), ids(r))
    }

    @Test
    fun aCorruptQueuedFileIsSkippedNotFatal() = runBlocking {
        val bad = File(dir, "pending/bad.json").apply { parentFile!!.mkdirs(); writeText("{not json") }
        queue("cap-a", "alice")
        val session = FakeSession(tokenOf("alice"))
        val r = repo(session)
        r.sync()
        r.signOut()
        assertTrue(bad.exists()) // kept, never deleted
        assertEquals(emptyList<String>(), ids(r))
    }

    @Test
    fun anOldCaptureWithNoOwnerIsKeptButNotUploaded() = runBlocking {
        val legacy = queue("cap-old", null)
        val r = repo(FakeSession(tokenOf("bob")))
        r.sync()
        assertFalse(seen.any { it.contains("cap-old") })
        assertTrue(legacy.exists())
    }

    @Test
    fun signOutStaysAvailableWithoutAnEmail() {
        val r = repo(FakeSession(jwt(JSONObject().put("sub", "carol"))))
        assertNull(r.account())
        assertTrue(r.signedIn())
    }

    @Test
    fun claimsAreReadAsJson() {
        val t = jwt(JSONObject().put("sub", "s-1").put("email", "ma\"a\\b@example.com").put("name", "माँ"))
        assertEquals("ma\"a\\b@example.com", claim(t, "email"))
        assertEquals("माँ", claim(t, "name"))
        assertEquals("s-1", claim(t, "sub"))
        assertNull(claim(jwt(JSONObject().put("sub", "s-1").put("email_verified", true)), "email"))
        assertNull(claim(null, "email"))
        assertNull(claim("not-a-jwt", "email"))
        assertNull(claim("a.!!!.c", "email"))
    }
}
