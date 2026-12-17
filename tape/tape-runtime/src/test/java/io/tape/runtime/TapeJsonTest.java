package io.tape.runtime;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;

class TapeJsonTest {

    @Test
    void serialisesMapsListsScalarsAndEscapesStrings() {
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("text", "a\"b\\c\n\t\u0001");
        root.put("number", 12);
        root.put("decimal", new java.math.BigDecimal("39.90"));
        root.put("bool", true);
        root.put("nil", null);
        List<Object> list = new ArrayList<>();
        list.add("x");
        list.add(2);
        root.put("list", list);

        assertEquals("{\"text\":\"a\\\"b\\\\c\\n\\t\\u0001\",\"number\":12,\"decimal\":39.90,\"bool\":true,"
                        + "\"nil\":null,\"list\":[\"x\",2]}",
                TapeJson.stringify(root, false));
    }

    @Test
    void prettyPrintsIndentedJson() {
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("a", 1);
        root.put("b", List.of("x", "y"));
        assertEquals("{\n  \"a\": 1,\n  \"b\": [\n    \"x\",\n    \"y\"\n  ]\n}", TapeJson.stringify(root, true));
    }
}
