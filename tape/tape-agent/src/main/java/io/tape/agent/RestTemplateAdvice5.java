package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.implementation.bytecode.assign.Assigner;

/**
 * Outbound HTTP capture for Spring 6.1+'s five-argument doExecute(URI, String, HttpMethod, RequestCallback,
 * ResponseExtractor). Public RestTemplate.execute(...) calls this overload directly, bypassing the 4-arg one.
 */
public final class RestTemplateAdvice5 {

    private RestTemplateAdvice5() {
    }

    @Advice.OnMethodEnter
    public static Object enter(
            @Advice.Argument(0) Object url,
            @Advice.Argument(1) Object uriTemplate,
            @Advice.Argument(2) Object method,
            @Advice.Argument(value = 3, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object callback,
            @Advice.Argument(value = 4, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object extractor) {
        try {
            Object[] wrapped = TapeRestTemplateSupport.begin5(url, uriTemplate, method, callback, extractor);
            if (wrapped == null) {
                return null;
            }
            callback = wrapped[0];
            extractor = wrapped[1];
            return wrapped[2];
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-client enter (5-arg)", t);
            return null;
        }
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Enter Object capture, @Advice.Thrown Throwable thrown) {
        try {
            TapeRestTemplateSupport.finish(capture, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-client exit advice (5-arg)", t);
        }
    }
}
