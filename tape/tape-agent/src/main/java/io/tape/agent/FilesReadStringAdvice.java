package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;

/** Files.readString(Path, Charset): suppress inner readAllBytes hooks so the read is recorded exactly once. */
public final class FilesReadStringAdvice {

    private FilesReadStringAdvice() {
    }

    @Advice.OnMethodEnter
    public static void enter() {
        TapeRuntime.pushSuppress();
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) Path path, @Advice.Return String value,
                            @Advice.Thrown Throwable thrown) {
        TapeRuntime.popSuppress();
        try {
            if (thrown == null && path != null && value != null) {
                TapeRuntime.recordFileReadContent(path.toString(), value.getBytes(StandardCharsets.UTF_8));
            }
        } catch (Throwable t) {
            TapeRuntime.adviceError("record Files.readString", t);
        }
    }
}
