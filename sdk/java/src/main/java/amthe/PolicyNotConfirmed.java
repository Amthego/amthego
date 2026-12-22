// SPDX-License-Identifier: Apache-2.0
package amthe;

/** The published rules have no valid receipt: they may not be in force. */
public final class PolicyNotConfirmed extends Exception {
    public final String reason;
    public final Response response;

    public PolicyNotConfirmed(String reason, Response response) {
        super("politique non confirmee : " + reason);
        this.reason = reason;
        this.response = response;
    }
}
