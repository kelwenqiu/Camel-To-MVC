package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.implementation.bytecode.assign.Assigner;

/** Wraps the StreamingHttpOutputMessage.Body passed to AbstractStreamingClientHttpRequest#setBody(). */
public final class StreamingClientHttpRequestSetBodyAdvice {

    private StreamingClientHttpRequestSetBodyAdvice() {
    }

    @Advice.OnMethodEnter
    public static void enter(@Advice.This Object request,
                             @Advice.Argument(value = 0, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object body) {
        try {
            body = TapeClientHttpSupport.wrapBody(request, body);
        } catch (Throwable t) {
            TapeRuntime.adviceError("client-http setBody advice", t);
        }
    }
}
