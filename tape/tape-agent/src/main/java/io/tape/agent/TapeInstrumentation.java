package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.agent.builder.AgentBuilder;
import net.bytebuddy.asm.Advice;

import java.io.File;
import java.lang.instrument.Instrumentation;
import java.nio.charset.Charset;
import java.nio.file.OpenOption;
import java.nio.file.Path;
import java.util.Properties;

import static net.bytebuddy.matcher.ElementMatchers.isConstructor;
import static net.bytebuddy.matcher.ElementMatchers.isInterface;
import static net.bytebuddy.matcher.ElementMatchers.hasSuperType;
import static net.bytebuddy.matcher.ElementMatchers.nameStartsWith;
import static net.bytebuddy.matcher.ElementMatchers.named;
import static net.bytebuddy.matcher.ElementMatchers.not;
import static net.bytebuddy.matcher.ElementMatchers.takesArguments;

/**
 * Installs the ByteBuddy transformers. Each category can be switched off independently.
 * Retransformation is enabled so JDK classes that are already loaded at premain time (FileInputStream, ...)
 * can be instrumented as well.
 */
final class TapeInstrumentation {

    private TapeInstrumentation() {
    }

    static void install(Instrumentation instrumentation) {
        if (TapeRuntime.isFileEnabled()) {
            installFileHooks(instrumentation);
        }
        if (TapeRuntime.isHttpServerEnabled()) {
            installHttpServerHooks(instrumentation);
        }
        if (TapeRuntime.isHttpClientEnabled()) {
            installHttpClientHooks(instrumentation);
        }
        if (TapeRuntime.isJdbcEnabled()) {
            installJdbcHooks(instrumentation);
        }
        if (TapeRuntime.isMessageEnabled()) {
            installMessageHooks(instrumentation);
        }
        warnIfDebug(instrumentation);
    }

    private static AgentBuilder base() {
        AgentBuilder.Listener listener = AgentBuilder.Listener.StreamWriting.toSystemError().withErrorsOnly();
        if (TapeRuntime.isDebug()) {
            listener = new AgentBuilder.Listener.Compound(listener,
                    AgentBuilder.Listener.StreamWriting.toSystemError().withTransformationsOnly());
        }
        return new AgentBuilder.Default()
                .with(AgentBuilder.RedefinitionStrategy.RETRANSFORMATION)
                .with(listener)
                .disableClassFormatChanges()
                .ignore(nameStartsWith("net.bytebuddy.")
                        .or(nameStartsWith("io.tape."))
                        .or(nameStartsWith("java.lang.invoke.")));
    }

    private static void installFileHooks(Instrumentation instrumentation) {
        base()
                .type(named("java.io.FileInputStream"))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(FileInputStreamAdvice.class)
                                .on(isConstructor().and(takesArguments(File.class)))))
                .type(named("java.io.FileOutputStream"))
                .transform((builder, type, loader, module, domain) -> builder
                        .visit(Advice.to(FileOutputStreamOpenAdvice.class)
                                .on(isConstructor().and(takesArguments(File.class, boolean.class))))
                        .visit(Advice.to(FileOutputStreamCloseAdvice.class)
                                .on(named("close").and(takesArguments(0)))))
                .type(named("java.nio.file.Files"))
                .transform((builder, type, loader, module, domain) -> builder
                        .visit(Advice.to(FilesReadAdvice.class)
                                .on(named("readAllBytes").and(takesArguments(Path.class))))
                        .visit(Advice.to(FilesReadStringAdvice.class)
                                .on(named("readString").and(takesArguments(Path.class, Charset.class))))
                        .visit(Advice.to(FilesWriteAdvice.class)
                                .on(named("write").and(takesArguments(Path.class, byte[].class, OpenOption[].class))))
                        .visit(Advice.to(FilesWriteStringAdvice.class)
                                .on(named("writeString").and(takesArguments(Path.class, CharSequence.class, OpenOption[].class)))))
                .installOn(instrumentation);
    }

    private static void installHttpServerHooks(Instrumentation instrumentation) {
        base()
                .type(named("org.springframework.web.servlet.DispatcherServlet"))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(DispatcherServletAdvice.class)
                                .on(named("doDispatch").and(takesArguments(2)))))
                .installOn(instrumentation);
    }

    private static void installHttpClientHooks(Instrumentation instrumentation) {
        base()
                .type(named("org.springframework.web.client.RestTemplate"))
                .transform((builder, type, loader, module, domain) -> builder
                        .visit(Advice.to(RestTemplateAdvice.class)
                                .on(named("doExecute").and(takesArguments(4))))
                        .visit(Advice.to(RestTemplateAdvice5.class)
                                .on(named("doExecute").and(takesArguments(5)))))
                .type(named("org.springframework.http.client.AbstractClientHttpRequest"))
                .transform((builder, type, loader, module, domain) -> builder
                        .visit(Advice.to(ClientHttpRequestGetBodyAdvice.class)
                                .on(named("getBody").and(takesArguments(0))))
                        .visit(Advice.to(ClientHttpRequestExecuteAdvice.class)
                                .on(named("execute").and(takesArguments(0)))))
                .type(named("org.springframework.http.client.AbstractStreamingClientHttpRequest"))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(StreamingClientHttpRequestSetBodyAdvice.class)
                                .on(named("setBody").and(takesArguments(1)))))
                .installOn(instrumentation);
    }

    private static void installJdbcHooks(Instrumentation instrumentation) {
        base()
                .type(hasSuperType(named("java.sql.Driver")).and(not(isInterface())))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(JdbcDriverAdvice.class)
                                .on(named("connect").and(takesArguments(String.class, Properties.class)))))
                .installOn(instrumentation);
    }

    private static void installMessageHooks(Instrumentation instrumentation) {
        base()
                .type(named("org.springframework.context.support.AbstractApplicationContext"))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(SpringEventAdvice.class)
                                .on(named("publishEvent").and(takesArguments(2)))))
                .type(named("org.springframework.kafka.core.KafkaTemplate"))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(KafkaSendAdvice.class)
                                .on(named("doSend").and(takesArguments(1)))))
                .type(named("org.springframework.amqp.rabbit.core.RabbitTemplate"))
                .transform((builder, type, loader, module, domain) -> builder.visit(
                        Advice.to(RabbitSendAdvice.class)
                                .on(named("doSend").and(takesArguments(4)))))
                .installOn(instrumentation);
    }

    private static void warnIfDebug(Instrumentation instrumentation) {
        if (TapeRuntime.isDebug()) {
            System.err.println("[tape] instrumentation installed; loaded classes can be retransformed="
                    + instrumentation.isRetransformClassesSupported());
        }
    }
}
