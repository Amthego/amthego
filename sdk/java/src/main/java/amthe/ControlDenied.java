// SPDX-License-Identifier: Apache-2.0
package amthe;

/** The server refused a control request (approval, mandate, revocation, emergency stop...). */
public final class ControlDenied extends Exception {
    public final String request, reason;
    public final Response response;

    public ControlDenied(String request, String reason, Response response) {
        super(request + " refuse : " + reason);
        this.request = request;
        this.reason = reason;
        this.response = response;
    }
}
