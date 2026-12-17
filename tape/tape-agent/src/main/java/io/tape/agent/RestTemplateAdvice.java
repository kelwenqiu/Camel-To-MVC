package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.implementation.bytecode.assign.Assigner;

/**
 * Outbound HTTP via Spring RestTemplate: wraps RequestCallback and ResponseExtractor so the actual request
 * bytes written and response bytes read are teed without consuming them twice. Parameters are Object with
 * dynamic typing; replacements are written back to the target method.
 */
public final class RestTemplateAdvice {

    private RestTemplateAdvice() {
    }

    @Advice.OnMethodEnter
    public static Object enter(
            @Advice.This Object self,
            @Advice.Argument(0) Object url,
            @Advice.Argument(1) Object method,
            @Advice.Argument(value = 2, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object callback,
            @Advice.Argument(value = 3, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object extractor) {
        try {
            Object[] wrapped = TapeRestTemplateSupport.begin4(self, url, method, callback, extractor);
            if (wrapped == null) {
                return null;
            }
            callback = wrapped[0];
            extractor = wrapped[1];
            return wrapped[2];
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-client enter", t);
            return null;
        }
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Enter Object capture, @Advice.Thrown Throwable thrown) {
        try {
            TapeRestTemplateSupport.finish(capture, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-client exit advice", t);
        }
    }
}
