package io.tape.runtime;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TapeRuntimeTest {

    @TempDir
    Path tmp;

    @Test
    void recordsHttpAndFileEventsWithBlobsRedactionAndFinishedManifest() throws Exception {
        Map<String, String> options = new LinkedHashMap<>();
        options.put("dir", tmp.resolve("runs").toString());
        options.put("run", "unit");
        options.put("fileRoot", tmp.resolve("files").toString());
        options.put("maxInlineBytes", "32");
        options.put("redactHeaders", "authorization,cookie");

        TapeRuntime.start(options);
        assertTrue(TapeRuntime.isRecording());
        Path runDir = TapeRuntime.getRunDir();
        assertEquals("unit", runDir.getFileName().toString());

        String longBody = "0123456789ABCDEFGHIJ-this-is-longer-than-sixteen-bytes";
        Map<String, String> reqHeaders = new LinkedHashMap<>();
        reqHeaders.put("Authorization", "Bearer secret");
        reqHeaders.put("Content-Type", "application/json");
        reqHeaders.put("X-Custom", "v");

        TapeRuntime.pushTrace("trace-1");
        assertEquals("trace-1", TapeRuntime.currentTraceId());
        TapeRuntime.recordHttpServer("trace-1", System.nanoTime(), "POST", "/api/x", "a=1", reqHeaders,
                "{\"hello\":\"world\"}".getBytes(StandardCharsets.UTF_8), "application/json",
                201, Map.of("Content-Type", "application/json"), longBody.getBytes(StandardCharsets.UTF_8),
                "text/plain", null);
        TapeRuntime.popTrace();

        Path file = tmp.resolve("files/out/result.txt");
        Files.createDirectories(file.getParent());
        Files.writeString(file, "file-content");
        TapeRuntime.recordFileWriteContent(file.toString(), "file-content".getBytes(StandardCharsets.UTF_8));
        TapeRuntime.recordFileReadContent(file.toString(), "file-content".getBytes(StandardCharsets.UTF_8));
        // Outside fileRoot: must be ignored.
        TapeRuntime.recordFileReadContent(tmp.resolve("elsewhere.txt").toString(), "nope".getBytes(StandardCharsets.UTF_8));

        Map<String, String> msgHeaders = new LinkedHashMap<>();
        msgHeaders.put("Authorization", "Bearer msg-secret");
        msgHeaders.put("event-class", "demo.OrderCreatedEvent");
        TapeRuntime.pushTrace("trace-1");
        TapeRuntime.recordMessage("trace-1", System.nanoTime(), "spring-event", "publish",
                "demo.OrderCreatedEvent", msgHeaders, "text/plain",
                "order-created".getBytes(StandardCharsets.UTF_8), null);
        TapeRuntime.popTrace();

        TapeRuntime.shutdown();
        assertFalse(TapeRuntime.isRecording());

        List<Path> requestFiles;
        try (Stream<Path> files = Files.list(runDir.resolve("requests"))) {
            requestFiles = files.filter(p -> p.getFileName().toString().endsWith(".json")).collect(Collectors.toList());
        }
        assertEquals(1, requestFiles.size());
        assertTrue(requestFiles.get(0).getFileName().toString().contains("POST-api-x"));
        String requestJson = Files.readString(requestFiles.get(0));
        assertTrue(requestJson.startsWith("{\n  \"runId\": \"unit\","));
        assertTrue(requestJson.contains("\"traceId\": \"trace-1\""));
        assertTrue(requestJson.contains("\"status\": 201"));
        assertTrue(requestJson.contains("\"authorization\": \"<redacted>\""));
        assertTrue(requestJson.contains("\"body\": \"{\\\"hello\\\":\\\"world\\\"}\""));
        assertTrue(requestJson.contains("\"bodyTruncated\": true"));
        assertTrue(requestJson.contains("\"bodyRef\": \"blobs/"));
        assertTrue(requestJson.contains("\"type\": \"message\""));
        assertTrue(requestJson.contains("\"channel\": \"spring-event\""));
        assertTrue(requestJson.contains("\"target\": \"demo.OrderCreatedEvent\""));
        assertTrue(requestJson.contains("\"payload\": \"order-created\""));
        assertTrue(requestJson.contains("\"payloadSize\": 13"));

        String background = Files.readString(runDir.resolve("background.json"));
        assertTrue(background.contains("\"operation\": \"write\""));
        assertTrue(background.contains("\"path\": \"out/result.txt\""));
        assertTrue(background.contains("\"content\": \"file-content\""));
        assertFalse(background.contains("elsewhere.txt"));

        String manifest = Files.readString(runDir.resolve("manifest.json"));
        assertTrue(manifest.contains("\"status\": \"finished\""));
        assertTrue(manifest.contains("\"requestFiles\": 1"));
        assertTrue(manifest.contains("\"runId\": \"unit\""));
        assertTrue(manifest.contains("\"http-server\": 1"));
        assertTrue(manifest.contains("\"file\": 2"));
        assertTrue(manifest.contains("\"message\": 1"));
        assertTrue(manifest.contains("\"capturedCategories\""));
        assertTrue(manifest.contains("\"http-client\""));
        assertTrue(manifest.contains("\"sql\""));
        assertTrue(manifest.contains("\"message\""));

        long blobs = Files.list(runDir.resolve("blobs")).count();
        assertEquals(1, blobs);
    }
}
