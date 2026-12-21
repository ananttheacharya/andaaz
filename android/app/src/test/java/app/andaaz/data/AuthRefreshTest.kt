package app.andaaz.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** A throttled token refresh keeps the session; only a dead refresh token signs out. */
class AuthRefreshTest {
    @Test
    fun throttlingThenSuccessKeepsTheSession() {
        var calls = 0
        val pauses = mutableListOf<Long>()
        val token = retryRefresh(pause = { pauses += it }) {
            calls++
            if (calls < 3) throw CognitoError("TooManyRequestsException")
            "fresh"
        }
        assertEquals("fresh", token)
        assertEquals(3, calls)
        assertEquals(listOf(500L, 1000L), pauses)
        assertFalse("throttling never signs out", terminalRefreshError("TooManyRequestsException"))
        assertFalse(terminalRefreshError("LimitExceededException"))
    }

    @Test
    fun aRevokedRefreshTokenStopsAtOnceAndSignsOut() {
        var calls = 0
        try {
            retryRefresh(pause = { fail("no retry for a dead token") }) { calls++; throw CognitoError("NotAuthorizedException") }
            fail("should throw")
        } catch (e: CognitoError) {
            assertEquals("NotAuthorizedException", e.message)
        }
        assertEquals(1, calls)
        assertTrue(terminalRefreshError("NotAuthorizedException"))
        assertTrue(terminalRefreshError("UserNotFoundException"))
    }

    @Test
    fun throttledEveryTimeGivesUpWithoutSigningOut() {
        var calls = 0
        try {
            retryRefresh(pause = {}) { calls++; throw CognitoError("TooManyRequestsException") }
            fail("should throw")
        } catch (e: CognitoError) {
            assertFalse(terminalRefreshError(e.message))
        }
        assertEquals(3, calls)
    }
}
