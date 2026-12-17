package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.nio.file.Path;

/** Files.readAllBytes(Path): record the bytes that were actually read (also backs Files.readString). */
public final class FilesReadAdvice {

    private FilesReadAdvice() {
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) Path path, @Advice.Return byte[] bytes,
                            @Advice.Thrown Throwable thrown) {
        if (thrown == null && path != null && bytes != null) {
            try {
                TapeRuntime.recordFileReadContent(path.toString(), bytes);
            } catch (Throwable t) {
                TapeRuntime.adviceError("record Files.readAllBytes", t);
            }
        }
    }
}
