package app.andaaz.data

import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Test

class AuthEmailTest {
    private fun jwt(payload: String) = "h." + Base64.getUrlEncoder().withoutPadding().encodeToString(payload.toByteArray()) + ".sig"

    @Test
    fun profileShowsTheTokensEmail() {
        assertEquals("maa@example.com", emailOf(jwt("""{"sub":"1","email_verified":true,"email" : "maa@example.com"}""")))
        assertEquals(null, emailOf(jwt("""{"sub":"1"}""")))
        assertEquals(null, emailOf(null))
        assertEquals(null, emailOf("not-a-jwt"))
    }
}
