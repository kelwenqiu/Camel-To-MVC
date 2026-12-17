package io.tape.agent;

import io.tape.runtime.TapeRuntime;

import java.io.InputStream;
import java.lang.instrument.Instrumentation;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.Map;
import java.util.jar.JarFile;

/**
 * Premain entry point.
 *
 * <p>Bootstrap plan: the agent jar contains tape-bootstrap.jar (the dependency-free tape-runtime module).
 * It is extracted to a temp file, appended to the bootstrap class loader search and TapeRuntime is loaded by
 * the bootstrap loader. This lets instrumented JDK classes (FileInputStream, FileOutputStream, Files) call the
 * runtime, while ByteBuddy itself never leaks into the bootstrap class path.</p>
 */
public final class TapeAgent {

    // Keeps the JarFile alive for the lifetime of the JVM.
    private static JarFile bootstrapJar;

    private TapeAgent() {
    }

    public static void premain(String agentArgs, Instrumentation instrumentation) {
        try {
            Map<String, String> options = AgentOptions.parse(agentArgs);
            Path runtimeJar = extractBootstrapRuntime();
            bootstrapJar = new JarFile(runtimeJar.toFile());
            instrumentation.appendToBootstrapClassLoaderSearch(bootstrapJar);

            // Force TapeRuntime to be defined by the bootstrap loader. All later references from this agent
            // (system loader) and from instrumented JDK classes resolve to this single class.
            Class.forName("io.tape.runtime.TapeRuntime", true, null);

            TapeRuntime.start(options);
            if (!TapeRuntime.isRecording()) {
                System.err.println("[tape] recorder is disabled or failed to start; the application continues uninstrumented");
                return;
            }
            System.err.println("[tape] recording run=" + TapeRuntime.getRunDir().getFileName()
                    + " -> " + TapeRuntime.getRunDir());
            TapeInstrumentation.install(instrumentation);
            TapeRuntime.markHookInstalled();
        } catch (Throwable t) {
            System.err.println("[tape] agent initialisation failed; application continues without recording: " + t);
            t.printStackTrace(System.err);
        }
    }

    private static Path extractBootstrapRuntime() throws Exception {
        try (InputStream in = TapeAgent.class.getResourceAsStream("/tape-bootstrap.jar")) {
            if (in == null) {
                throw new IllegalStateException("tape-bootstrap.jar missing from agent jar");
            }
            Path tmp = Files.createTempFile("tape-bootstrap-", ".jar");
            Files.copy(in, tmp, StandardCopyOption.REPLACE_EXISTING);
            tmp.toFile().deleteOnExit();
            return tmp;
        }
    }

    @SuppressWarnings("unused")
    private static Path selfJar() throws Exception {
        URI uri = TapeAgent.class.getProtectionDomain().getCodeSource().getLocation().toURI();
        return Paths.get(uri);
    }
}
