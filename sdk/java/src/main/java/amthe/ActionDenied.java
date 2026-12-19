// SPDX-License-Identifier: Apache-2.0
package amthe;

/** The server refused the action, or did not give a full signed token. approvalId is set when a human must approve. */
public final class ActionDenied extends Exception {
    /** ruleText: the rule as written ("MAY pay_invoice &lt;=500"), with reasons forbidden and
     *  conditions_not_met (server 0.2.16 and later); null otherwise. */
    public final String action, reason, rule, ruleText, approvalId;
    public final Response response;

    public ActionDenied(String action, String reason, String rule, String approvalId, Response response) {
        this(action, reason, rule, null, approvalId, response);
    }

    public ActionDenied(String action, String reason, String rule, String ruleText, String approvalId, Response response) {
        super("action " + action + " refused: " + reason + shown(rule, ruleText));
        this.action = action;
        this.reason = reason;
        this.rule = rule;
        this.ruleText = ruleText == null || ruleText.isEmpty() ? null : ruleText;
        this.approvalId = approvalId;
        this.response = response;
    }

    private static String shown(String rule, String ruleText) {
        String s = ruleText != null && !ruleText.isEmpty() ? ruleText : rule;
        return s != null && !s.isEmpty() ? " (" + s + ")" : "";
    }
}
