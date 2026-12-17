package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.nio.file.Path;

/** Files.write(Path, byte[], OpenOption...): record the bytes written. */
public final class FilesWriteAdvice {

    private FilesWriteAdvice() {
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) Path path, @Advice.Argument(1) byte[] bytes,
                            @Advice.Thrown Throwable thrown) {
        if (thrown == null && path != null && bytes != null) {
            try {
                TapeRuntime.recordFileWriteContent(path.toString(), bytes);
            } catch (Throwable t) {
                TapeRuntime.adviceError("record Files.write", t);
            }
        }
    }
}
