package app.andaaz.data

import org.junit.Assert.assertEquals
import org.junit.Test

/** Same expectations as the server's round_kitchen_qty, so list and step text agree. */
class KitchenAmountTest {
    @Test
    fun spoons() {
        assertEquals("¼ tsp", kitchenAmount(0.234, "tsp")) // the tea recipe's "0.234 teaspoons"
        assertEquals("1½ tsp", kitchenAmount(1.3748, "tsp")) // server: 1.3748 tsp -> "1½ tsp"
        assertEquals("a pinch", kitchenAmount(0.082, "tsp")) // server: 0.082 tsp -> "a pinch"
        assertEquals("¾ tbsp", kitchenAmount(0.7, "tbsp"))
        assertEquals("2 tbsp", kitchenAmount(2.0, "tbsp"))
        assertEquals("⅛ tbsp", kitchenAmount(0.03, "tbsp"))
    }

    @Test
    fun cupsAndKatoris() {
        assertEquals("⅔ cup", kitchenAmount(0.66, "cup"))
        assertEquals("1 katori", kitchenAmount(1.1, "katori"))
        assertEquals("2¼ cups", kitchenAmount(2.2, "cup"))
        assertEquals("⅛ cup", kitchenAmount(0.1, "cup"))
    }

    @Test
    fun bigSpoonCountsStepUpLikeTheServer() { // promote_spoon_unit's own answers
        assertEquals("1¼ cups", kitchenAmount(20.0, "tbsp"))
        assertEquals("2½ cups", kitchenAmount(40.0, "tbsp"))
        assertEquals("2 cups", kitchenAmount(90.0, "tsp"))
        assertEquals("4 tbsp", kitchenAmount(12.0, "tsp"))
        assertEquals("10 tbsp", kitchenAmount(30.0, "tsp"))
        assertEquals("7 tsp", kitchenAmount(7.0, "tsp"))
        assertEquals("15 tbsp", kitchenAmount(15.0, "tbsp"))
        assertEquals("20 chammach", kitchenAmount(20.0, "chammach")) // no exact ratio: stays
    }

    @Test
    fun otherUnitsKeepOneDecimal() {
        assertEquals("1 package", kitchenAmount(1.0, "package"))
        assertEquals("2.5 slice", kitchenAmount(2.5, "slice"))
    }
}
