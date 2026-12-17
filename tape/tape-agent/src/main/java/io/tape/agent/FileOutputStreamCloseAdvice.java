package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

/** FileOutputStream.close(): snapshot the final file contents as a "write" event. */
public final class FileOutputStreamCloseAdvice {

    private FileOutputStreamCloseAdvice() {
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.This Object stream) {
        try {
            TapeRuntime.onOutputStreamClose(stream);
        } catch (Throwable t) {
            TapeRuntime.adviceError("record FileOutputStream close", t);
        }
    }
}
