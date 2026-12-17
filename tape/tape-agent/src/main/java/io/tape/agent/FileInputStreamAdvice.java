package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.io.File;

/** FileInputStream(File): the String constructor delegates to this one on supported JDKs. */
public final class FileInputStreamAdvice {

    private FileInputStreamAdvice() {
    }

    // Note: ByteBuddy cannot catch exceptions thrown by a constructor; OnMethodExit without onThrowable
    // runs only on normal return, which is exactly what we want for a successfully opened stream.
    @Advice.OnMethodExit
    public static void exit(@Advice.Argument(0) File file) {
        if (file != null) {
            try {
                TapeRuntime.recordFileRead(file.getPath());
            } catch (Throwable t) {
                TapeRuntime.adviceError("record FileInputStream", t);
            }
        }
    }
}
