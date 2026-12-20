package app.andaaz.ui.screens

import app.andaaz.R
import org.junit.Assert.assertEquals
import org.junit.Test

class AuthErrorTest {
    @Test
    fun cognitoErrorsGetClearMessages() {
        assertEquals(R.string.err_exists, authError("UsernameExistsException"))
        assertEquals(R.string.err_password, authError("InvalidPasswordException"))
        assertEquals(R.string.err_code, authError("CodeMismatchException"))
        assertEquals(R.string.err_code_expired, authError("ExpiredCodeException"))
        assertEquals(R.string.err_limit, authError("LimitExceededException"))
        assertEquals(null, authError("NotAuthorizedException")) // wrong password: the generic message
        assertEquals(null, authError("offline"))
    }
}
