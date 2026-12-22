// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Execution receipts (spec 7.11) and ledger entries (docs/GRAND_LIVRE_SPEC.md): the texts the
 * server signs, their checks, and the exact ledger amount. A port of the Python and TypeScript SDKs
 * (2026-12-22). The requests themselves are {@link Agent#reportExecution}, {@link Agent#reportLedger}
 * and {@link Agent#executionStatus}.
 */
public final class Receipts {
    private Receipts() {}

    private static String g(Map<String, String> f, String k) {
        String v = f.get(k);
        return v == null ? "" : v;
    }

    private static boolean has(Map<String, String> f, String k) {
        return f.get(k) != null && !f.get(k).isEmpty();
    }

    /** Hash of an execution result: bytes as they are, text in UTF-8, any other value in canonical JSON. */
    public static String resultSha256(Object result) {
        byte[] data = result instanceof byte[] b ? b
            : result instanceof String s ? s.getBytes(StandardCharsets.UTF_8) : Json.canonicalArgs(result);
        return Json.sha256Hex(data);
    }

    /** The text of an execution receipt the server signs. */
    public static String executionReceiptMessage(Map<String, String> f) {
        StringBuilder m = new StringBuilder("amthe-execution-receipt-v1\naudit_hash=").append(g(f, "audit_hash"))
            .append("\nagent=").append(g(f, "agent")).append("\naction=").append(g(f, "action"));
        if (has(f, "request_id")) m.append("\nrequest_id=").append(f.get("request_id"));
        m.append("\nexecutor=").append(g(f, "executor")).append("\nstatus=").append(g(f, "status"));
        if (has(f, "result_sha256")) m.append("\nresult_sha256=").append(f.get("result_sha256").toLowerCase(java.util.Locale.ROOT));
        if (has(f, "detail")) m.append("\ndetail=").append(f.get("detail"));
        return m.append("\nrecorded_at=").append(g(f, "recorded_at")).toString();
    }

    /** The text of a ledger entry the server signs. */
    public static String ledgerMessage(Map<String, String> f) {
        StringBuilder m = new StringBuilder("amthe-ledger-entry-v1\nledger_ref=").append(g(f, "ledger_ref"))
            .append("\nsource=").append(g(f, "source"));
        for (String k : new String[] {"audit_hash", "agent"}) if (has(f, k)) m.append('\n').append(k).append('=').append(f.get(k));
        m.append("\naction=").append(g(f, "action")).append("\nstatus=").append(g(f, "status"));
        for (String k : new String[] {"amount", "currency"}) if (has(f, k)) m.append('\n').append(k).append('=').append(f.get(k));
        if (has(f, "payee_arg") && has(f, "payee_sha256")) {
            m.append("\npayee_arg=").append(f.get("payee_arg")).append("\npayee_sha256=").append(f.get("payee_sha256"))
                .append("\npayee_checked=").append(g(f, "payee_checked"));
        }
        return m.append("\nverdict=").append(g(f, "verdict")).append("\nrecorded_at=").append(g(f, "recorded_at")).toString();
    }

    static void checkServerSigned(String what, String msg, String hashField, String hashName, String sig, String serverKey)
            throws ControlDenied {
        byte[] data = msg.getBytes(StandardCharsets.UTF_8);
        if (!("sha256:" + Json.sha256Hex(data)).equals(hashField)) throw new ControlDenied(what, hashName, null);
        if (!Signing.verifyHex(data, sig, serverKey.strip())) throw new ControlDenied(what, "bad_server_signature", null);
    }

    /** Checks a receipt's hash and the server's signature; throws ControlDenied otherwise. */
    public static void verifyExecutionReceipt(Map<String, String> f, String serverKey) throws ControlDenied {
        checkServerSigned("execution_receipt", executionReceiptMessage(f), f.get("receipt_hash"), "bad_receipt_hash",
            f.get("server_signature"), serverKey);
    }

    /** Checks a ledger verdict's hash and the server's signature; throws ControlDenied otherwise. */
    public static void verifyLedgerEntry(Map<String, String> f, String serverKey) throws ControlDenied {
        checkServerSigned("ledger_entry", ledgerMessage(f), f.get("entry_hash"), "bad_entry_hash", f.get("server_signature"), serverKey);
    }

    private static final Pattern AMOUNT = Pattern.compile("([+-]?)(\\d*)(?:\\.(\\d*))?(?:[eE]([+-]?\\d+))?");

    /** The amount sent to the ledger, never rounded: the exact decimal form, without useless zeros. */
    public static String ledgerAmount(String x) {
        String s = x == null ? "" : x.strip();
        Matcher m = AMOUNT.matcher(s);
        String in = m.matches() ? (m.group(2) == null ? "" : m.group(2)) : null;
        String fr = m.matches() && m.group(3) != null ? m.group(3) : "";
        if (in == null || (in.isEmpty() && fr.isEmpty())) throw new IllegalArgumentException("montant invalide : " + x);
        int exp = 0;
        if (m.group(4) != null) {
            try {
                exp = Integer.parseInt(m.group(4));
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException("montant invalide : " + x);
            }
            if (Math.abs(exp) > 1000) throw new IllegalArgumentException("montant invalide : " + x);
        }
        String digits = in + fr;
        int point = in.length() + exp;
        if (point < 0) {
            digits = "0".repeat(-point) + digits;
            point = 0;
        }
        if (point > digits.length()) digits += "0".repeat(point - digits.length());
        String i = digits.substring(0, point).replaceFirst("^0+", "");
        if (i.isEmpty()) i = "0";
        String f = digits.substring(point).replaceFirst("0+$", "");
        String out = f.isEmpty() ? i : i + "." + f;
        return out.equals("0") || !"-".equals(m.group(1)) ? out : "-" + out;
    }
}
