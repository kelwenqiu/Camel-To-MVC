package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.io.File;

/** FileOutputStream(File, boolean): all file-name based constructors delegate to this one. */
public final class FileOutputStreamOpenAdvice {

    private FileOutputStreamOpenAdvice() {
    }

    // Runs only on normal constructor return (see FileInputStreamAdvice).
    @Advice.OnMethodExit
    public static void exit(@Advice.This Object stream, @Advice.Argument(0) File file) {
        if (file != null) {
            try {
                TapeRuntime.onOutputStreamOpen(stream, file.getPath());
            } catch (Throwable t) {
                TapeRuntime.adviceError("record FileOutputStream open", t);
            }
        }
    }
}
