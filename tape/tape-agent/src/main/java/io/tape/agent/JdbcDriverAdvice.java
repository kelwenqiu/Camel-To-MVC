package io.tape.agent;

import io.tape.runtime.TapeRuntime;
import net.bytebuddy.asm.Advice;

import java.sql.Connection;

/** Wraps the Connection returned by any java.sql.Driver#connect with the recording proxy. */
public final class JdbcDriverAdvice {

    private JdbcDriverAdvice() {
    }

    @Advice.OnMethodExit
    public static void exit(@Advice.Return(readOnly = false) Connection connection) {
        if (connection != null) {
            try {
                connection = TapeJdbc.wrap(connection);
            } catch (Throwable t) {
                TapeRuntime.adviceError("jdbc wrap connection", t);
            }
        }
    }
}
