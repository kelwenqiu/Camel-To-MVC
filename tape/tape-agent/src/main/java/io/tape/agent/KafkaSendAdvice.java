package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

/** Records Spring Kafka KafkaTemplate.doSend(ProducerRecord). */
public final class KafkaSendAdvice {

    private KafkaSendAdvice() {
    }

    @Advice.OnMethodEnter
    public static long enter() {
        return System.nanoTime();
    }

    @Advice.OnMethodExit(onThrowable = Throwable.class)
    public static void exit(@Advice.Argument(0) Object producerRecord,
                            @Advice.Enter long startNanos,
                            @Advice.Thrown Throwable thrown) {
        try {
            TapeMessageSupport.kafkaSent(startNanos, producerRecord, thrown);
        } catch (Throwable t) {
            TapeRuntime.adviceError("message.kafka advice", t);
        }
    }
}
