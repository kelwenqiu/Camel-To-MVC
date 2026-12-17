package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

/** Records Spring AMQP RabbitTemplate.doSend(String exchange, String routingKey, Message, CorrelationData). */
public final class RabbitSendAdvice {

    private RabbitSendAdvice() {
    }

    @Advice.OnMethodEnter
    public static long enter() {
        return System.nanoTime();
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) String exchange,
                            @Advice.Argument(1) String routingKey,
                            @Advice.Argument(2) Object message,
                            @Advice.Enter long startNanos,
                            @Advice.Thrown Throwable thrown) {
        try {
            TapeMessageSupport.rabbitSent(startNanos, exchange, routingKey, message, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("message.rabbitmq advice", t);
        }
    }
}
