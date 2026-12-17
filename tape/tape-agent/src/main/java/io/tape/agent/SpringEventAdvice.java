package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

/** Records Spring ApplicationEvent publishes (AbstractApplicationContext.publishEvent(Object, ResolvableType)). */
public final class SpringEventAdvice {

    private SpringEventAdvice() {
    }

    @Advice.OnMethodEnter
    public static long enter() {
        return System.nanoTime();
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) Object event,
                            @Advice.Argument(1) Object eventType,
                            @Advice.Enter long startNanos,
                            @Advice.Thrown Throwable thrown) {
        try {
            TapeMessageSupport.springEvent(startNanos, event, eventType, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("message.spring-event advice", t);
        }
    }
}
