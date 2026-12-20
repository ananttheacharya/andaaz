package app.andaaz.ui.screens

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LinkTest {
    @Test
    fun videoLinksGoToTheServerAndRecipePagesOpenInTheApp() {
        assertTrue(isVideoLink("https://youtu.be/abc"))
        assertTrue(isVideoLink("https://www.youtube.com/watch?v=abc"))
        assertTrue(isVideoLink("https://m.facebook.com/x/videos/1"))
        assertTrue(isVideoLink("https://cdn.example.com/clip.MP4?sig=1"))
        assertFalse(isVideoLink("https://www.allrecipes.com/recipe/254819/taco-bake-casserole/"))
        assertFalse(isVideoLink("https://notyoutube.com/x"))
        assertFalse(isVideoLink("not a link"))
    }

    @Test
    fun linkIsFoundInSharedText() {
        assertEquals("https://example.com/r/1", findLink("Try this! https://example.com/r/1 so good"))
    }
}
