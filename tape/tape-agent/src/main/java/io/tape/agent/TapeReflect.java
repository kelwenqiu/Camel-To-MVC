package io.tape.agent;

import java.lang.reflect.Constructor;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/** Small reflection helper used by the framework-agnostic advice support classes. */
final class TapeReflect {

    private TapeReflect() {
    }

    static Object call(Object target, String name, Object... args) throws Throwable {
        if (target == null) {
            throw new NullPointerException("target is null for " + name);
        }
        Method m = findMethod(target.getClass(), name, args);
        if (m == null) {
            throw new NoSuchMethodException(target.getClass().getName() + "." + name);
        }
        try {
            if (!m.canAccess(target)) {
                m.trySetAccessible();
            }
            return m.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw e.getCause() == null ? e : e.getCause();
        }
    }

    private static Method findMethod(Class<?> type, String name, Object[] args) {
        int count = args == null ? 0 : args.length;
        for (Method m : type.getMethods()) {
            if (!m.getName().equals(name) || m.getParameterCount() != count) {
                continue;
            }
            Class<?>[] params = m.getParameterTypes();
            boolean ok = true;
            for (int i = 0; i < count; i++) {
                if (!compatible(params[i], args[i])) {
                    ok = false;
                    break;
                }
            }
            if (ok) {
                return m;
            }
        }
        return null;
    }

    static Object constructSingleArg(Class<?> type, Object arg) throws Throwable {
        for (Constructor<?> c : type.getConstructors()) {
            Class<?>[] params = c.getParameterTypes();
            if (params.length == 1 && compatible(params[0], arg)) {
                try {
                    if (!c.canAccess(null) && arg != null) {
                        c.trySetAccessible();
                    }
                    return c.newInstance(arg);
                } catch (InvocationTargetException e) {
                    throw e.getCause() == null ? e : e.getCause();
                }
            }
        }
        throw new NoSuchMethodException(type.getName() + ".<init>(" + (arg == null ? "null" : arg.getClass().getName()) + ")");
    }

    static Class<?> loadClass(String name, ClassLoader preferred) throws ClassNotFoundException {
        if (preferred != null) {
            try {
                return Class.forName(name, false, preferred);
            } catch (ClassNotFoundException ignored) {
                // try next
            }
        }
        ClassLoader tccl = Thread.currentThread().getContextClassLoader();
        if (tccl != null && tccl != preferred) {
            try {
                return Class.forName(name, false, tccl);
            } catch (ClassNotFoundException ignored) {
                // try next
            }
        }
        return Class.forName(name, false, TapeReflect.class.getClassLoader());
    }

    static boolean compatible(Class<?> param, Object arg) {
        if (arg == null) {
            return !param.isPrimitive();
        }
        if (param.isInstance(arg)) {
            return true;
        }
        if (param.isPrimitive()) {
            Class<?> boxed = box(param);
            return boxed != null && boxed.isInstance(arg);
        }
        return false;
    }

    private static Class<?> box(Class<?> primitive) {
        if (primitive == int.class) return Integer.class;
        if (primitive == long.class) return Long.class;
        if (primitive == boolean.class) return Boolean.class;
        if (primitive == short.class) return Short.class;
        if (primitive == byte.class) return Byte.class;
        if (primitive == char.class) return Character.class;
        if (primitive == float.class) return Float.class;
        if (primitive == double.class) return Double.class;
        return null;
    }
}
