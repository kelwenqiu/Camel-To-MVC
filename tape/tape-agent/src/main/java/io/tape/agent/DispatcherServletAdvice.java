package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.implementation.bytecode.assign.Assigner;

/**
 * Inbound HTTP: wraps the request/response before DispatcherServlet.doDispatch and records the raw HTTP
 * exchange. Parameters are received as Object with dynamic typing so this advice class has no compile-time
 * dependency on Servlet or Spring types; modified parameters are written back to the target method by ByteBuddy.
 */
public final class DispatcherServletAdvice {

    private DispatcherServletAdvice() {
    }

    @Advice.OnMethodEnter
    public static Object enter(
            @Advice.Argument(value = 0, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object request,
            @Advice.Argument(value = 1, readOnly = false, typing = Assigner.Typing.DYNAMIC) Object response) {
        try {
            Object[] wrapped = TapeHttpServerSupport.enter(request, response);
            if (wrapped == null) {
                return null;
            }
            request = wrapped[0];
            response = wrapped[1];
            return wrapped[2];
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-server enter", t);
            return null;
        }
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Enter Object context, @Advice.Thrown Throwable thrown) {
        try {
            TapeHttpServerSupport.exit(context, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("http-server exit advice", t);
        }
    }
}
