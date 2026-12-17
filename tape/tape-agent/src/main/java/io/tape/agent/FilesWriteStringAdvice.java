package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;

/** Files.writeString(Path, CharSequence, OpenOption...): suppress inner write hooks so it is recorded once. */
public final class FilesWriteStringAdvice {

    private FilesWriteStringAdvice() {
    }

    @Advice.OnMethodEnter
    public static void enter() {
        TapeRuntime.pushSuppress();
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) Path path, @Advice.Argument(1) CharSequence value,
                            @Advice.Thrown Throwable thrown) {
        TapeRuntime.popSuppress();
        try {
            if (thrown == null && path != null && value != null) {
                TapeRuntime.recordFileWriteContent(path.toString(), value.toString().getBytes(StandardCharsets.UTF_8));
            }
        } catch (Throwable t) {
            TapeRuntime.adviceError("record Files.writeString", t);
        }
    }
}
