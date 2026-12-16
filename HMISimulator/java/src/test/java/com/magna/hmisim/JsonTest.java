package com.magna.hmisim;

import java.util.List;
import java.util.Map;

/** Self-contained tests for {@link Json} (JDK only, no test framework). Exit code 1 on failure. */
public final class JsonTest {
    private static int checks;
    private static int failed;

    private JsonTest() {}

    private static void eq(Object a, Object b, String what) {
        checks++;
        if (!a.equals(b)) {
            failed++;
            System.out.println("FAIL " + what + ": " + a + " != " + b);
        }
    }

    @SuppressWarnings("unchecked")
    public static void main(String[] args) {
        Map<String, Object> m = Json.parseObject("{\"a\": 1, \"b\": [true, false, null, -2.5e1], \"c\": \"x\\\"\\u00e9\\n\", \"d\": {}}");
        eq(m.get("a"), 1.0, "number");
        eq(((List<Object>) m.get("b")).get(3), -25.0, "exponent");
        eq(((List<Object>) m.get("b")).get(0), Boolean.TRUE, "bool");
        eq(m.get("c"), "x\"é\n", "escapes");
        eq(Json.write(m), "{\"a\":1,\"b\":[true,false,null,-25],\"c\":\"x\\\"é\\n\",\"d\":{}}", "round trip");
        eq(Json.write(Map.of("v", 0.25)), "{\"v\":0.25}", "fraction");
        boolean threw = false;
        try {
            Json.parse("{\"a\":}");
        } catch (IllegalArgumentException e) {
            threw = true;
        }
        eq(threw, true, "rejects bad input");
        System.out.println("JsonTest: " + checks + " checks, " + failed + " failed");
        System.exit(failed == 0 ? 0 : 1);
    }
}
