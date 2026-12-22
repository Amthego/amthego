// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.nio.charset.StandardCharsets;
import java.util.Map;

/**
 * AMTHE around agent framework tools (2026-12-22): a port of sdk/python/amthe_frameworks.py and
 * sdk/typescript/src/frameworks.ts.
 *
 * <p>A guarded tool takes its arguments as JSON text and returns text, which is the shape of a
 * Spring AI {@code ToolCallback.call(String)} and of a LangChain4j {@code ToolExecutor}:
 *
 * <pre>{@code
 * ToolGuard gate = new ToolGuard(bot, guard);
 * ToolGuard.Tool refund = gate.guard("refund_order", "amount", json -> refundOrder(json));
 * // LangChain4j: (request, memoryId) -> refund.call(request.arguments())
 * // Spring AI:   a ToolCallback whose call(String input) returns refund.call(input)
 * }</pre>
 *
 * <p>Each call runs only with a VERIFIED AMTHE authorization: a token signed by the server for this
 * action, this agent, this amount and these exact arguments, bound to the agent's key, checked then
 * consumed before the call. Otherwise the tool does not run, and the model gets the refusal as the
 * tool's result, to go on another way ({@code raise}: the ActionDenied is thrown instead).
 *
 * <ul>
 *   <li>Closed by default: server unreachable or token invalid, the tool does not run
 *       ({@code amthe_indisponible}, {@code jeton_invalide}).
 *   <li>The tool gets the canonical JSON of the arguments the token binds.
 * </ul>
 *
 * <p>This class imports no framework.
 */
public final class ToolGuard {
    /** A tool that takes JSON arguments and returns text. */
    @FunctionalInterface
    public interface Tool {
        String call(String jsonArguments) throws Exception;
    }

    public final Agent agent;
    /** Checks the token (with its replay store or online check, if set). */
    public final Guard guard;

    public ToolGuard(Agent agent, Guard guard) {
        if (agent == null || guard == null) throw new IllegalArgumentException("agent et guard requis");
        this.agent = agent;
        this.guard = guard;
    }

    /** What the model gets as the result of a refused tool. */
    public static String refusalText(ActionDenied e) {
        String s = "Refused by Amthego: action " + quote(e.action) + ", reason " + e.reason;
        if (e.ruleText != null && !e.ruleText.isEmpty()) s += ", rule " + quote(e.ruleText);
        else if (e.rule != null && !e.rule.isEmpty()) s += ", rule " + e.rule;
        return s + ". The tool was not run.";
    }

    private static String quote(String s) {
        return new String(Json.canonicalArgs(s), StandardCharsets.UTF_8);
    }

    /**
     * Authorizes {@code action} with these JSON arguments, then checks and consumes the token.
     * Returns the canonical JSON of the arguments the token binds; throws ActionDenied otherwise.
     */
    public String check(String action, String jsonArguments, String amountArg) throws ActionDenied {
        Object v;
        byte[] body;
        try {
            v = Json.parseArgs(jsonArguments == null || jsonArguments.isEmpty() ? "{}" : jsonArguments);
            if (!(v instanceof Map)) throw new Json.ArgsException("pas un objet");
            body = Json.canonicalArgs(v);
        } catch (RuntimeException e) {
            throw new ActionDenied(action, "arguments_illisibles", null, null, null, null);
        }
        String amount = null;
        if (amountArg != null) {
            Object a = ((Map<?, ?>) v).get(amountArg);
            if (a instanceof String s) amount = s;
            else if (a instanceof Number) amount = new String(Json.canonicalArgs(a), StandardCharsets.UTF_8);
            else throw new ActionDenied(action, "missing_amount", null, null, null, null);
        }
        Token t;
        try {
            t = agent.authorize(action, new Agent.Options().amount(amount).args(v).bindKey(true));
        } catch (ActionDenied e) {
            throw e;
        } catch (Exception e) {
            throw new ActionDenied(action, "amthe_indisponible:" + e.getClass().getSimpleName(), null, null, null, null);
        }
        try {
            guard.run(t, action, () -> null, new Guard.Call().agent(agent.name).amount(amount).args(v).proof(agent.prove(t, body), body));
        } catch (Unauthorized e) {
            throw new ActionDenied(action, "jeton_invalide:" + e.reason, null, null, null, null);
        } catch (Exception e) {
            throw new ActionDenied(action, "amthe_indisponible:" + e.getClass().getSimpleName(), null, null, null, null);
        }
        return new String(body, StandardCharsets.UTF_8);
    }

    /** {@code tool} guarded for {@code action}; the refusal is the tool's result. */
    public Tool guard(String action, String amountArg, Tool tool) {
        return guard(action, amountArg, tool, false);
    }

    /** {@code tool} guarded for {@code action}; with {@code raise}, a refusal throws ActionDenied. */
    public Tool guard(String action, String amountArg, Tool tool, boolean raise) {
        if (action == null || action.isEmpty()) throw new IllegalArgumentException("action requise");
        return json -> {
            String bound;
            try {
                bound = check(action, json, amountArg);
            } catch (ActionDenied e) {
                if (raise) throw e;
                return refusalText(e);
            }
            return tool.call(bound);
        };
    }
}
