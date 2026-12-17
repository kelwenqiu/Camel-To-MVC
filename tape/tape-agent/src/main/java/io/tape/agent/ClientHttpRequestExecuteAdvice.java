package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.implementation.bytecode.assign.Assigner;

/** Captures every Spring ClientHttpRequest execution (RestClient, RestTemplate fallback, custom factories). */
public final class ClientHttpRequestExecuteAdvice {

    private ClientHttpRequestExecuteAdvice() {
    }

    @Advice.OnMethodEnter
    public static Object enter(@Advice.This Object request) {
        try {
            return TapeClientHttpSupport.beginExecute(request);
        } catch (Throwable t) {
            TapeRuntime.adviceError("client-http execute enter", t);
            return null;
        }
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Enter Object capture,
                            @Advice.Return(readOnly = false, typing = Assigner.Typing.DYNAMIC) Object response,
                            @Advice.Thrown Throwable thrown) {
        try {
            response = TapeClientHttpSupport.endExecute(capture, response, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("client-http execute exit", t);
        }
    }
}
