package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.implementation.bytecode.assign.Assigner;

/** Tees the request body OutputStream returned by AbstractClientHttpRequest#getBody(). */
public final class ClientHttpRequestGetBodyAdvice {

    private ClientHttpRequestGetBodyAdvice() {
    }

    @Advice.OnMethodExit
    public static void exit(@Advice.This Object request,
                            @Advice.Return(readOnly = false, typing = Assigner.Typing.DYNAMIC) Object body) {
        try {
            body = TapeClientHttpSupport.wrapBodyStream(request, body);
        } catch (Throwable t) {
            TapeRuntime.adviceError("client-http getBody advice", t);
        }
    }
}
