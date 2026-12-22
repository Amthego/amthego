// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLServerSocket;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/**
 * Red team 2026-12-22, continued: the online guard behind TLS (AMTHE_TLS_CA_PATH), against the same
 * fake server. Honest: valid. Another name than the certificate's, or a plain guard against the TLS
 * server: refused. drip (one byte every 100 ms inside TLS) and slow_record (the signed answer, its
 * encrypted bytes sent one at a time by a relay): refused within the timeout. A fast relay gives
 * valid: the refusal comes from the timeout. Certificates made by openssl; skipped without it.
 */
class GuardOnlineTlsTest {
    static Path dir;
    static SSLContext serverCtx;

    @BeforeAll
    static void pki() throws Exception {
        try {
            new ProcessBuilder("openssl", "version").start().waitFor();
        } catch (Exception e) {
            return;
        }
        dir = Files.createTempDirectory("amthe_tls_hostile_");
        MutualTlsTest.ca(dir, "ca");
        MutualTlsTest.issue(dir, "ca", "srv", "ec", "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n");
        MutualTlsTest.openssl(dir, "pkcs12", "-export", "-in", "srv.pem", "-inkey", "srv.key", "-passout", "pass:test", "-out", "srv.p12");
        KeyStore ks = KeyStore.getInstance("PKCS12");
        try (InputStream in = Files.newInputStream(dir.resolve("srv.p12"))) {
            ks.load(in, "test".toCharArray());
        }
        KeyManagerFactory kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        kmf.init(ks, "test".toCharArray());
        serverCtx = SSLContext.getInstance("TLS");
        serverCtx.init(kmf.getKeyManagers(), null, null);
    }

    @AfterEach
    void clear() {
        System.clearProperty("AMTHE_TLS_CA_PATH");
        System.clearProperty("AMTHE_TLS_SERVER_NAME");
    }

    static void daemon(Runnable r) {
        Thread t = new Thread(r);
        t.setDaemon(true);
        t.start();
    }

    /** Forwards to port; what the server sends goes back one byte every delayMs (0: as it comes). */
    static ServerSocket relay(int port, long delayMs) throws Exception {
        ServerSocket ss = new ServerSocket(0, 50, InetAddress.getLoopbackAddress());
        daemon(() -> {
            try (Socket c = ss.accept(); Socket up = new Socket(InetAddress.getLoopbackAddress(), port)) {
                daemon(() -> {
                    try {
                        c.getInputStream().transferTo(up.getOutputStream());
                    } catch (Exception ignored) {
                        // closed
                    }
                });
                InputStream in = up.getInputStream();
                OutputStream out = c.getOutputStream();
                if (delayMs == 0) {
                    in.transferTo(out);
                    return;
                }
                int b;
                while ((b = in.read()) >= 0) {
                    out.write(b);
                    out.flush();
                    Thread.sleep(delayMs);
                }
            } catch (Exception ignored) {
                // closed
            }
        });
        return ss;
    }

    @ParameterizedTest
    @CsvSource({"honest,valid,,0", "honest,status_unavailable,example.com,0", "honest,status_unavailable,plain,0",
        "drip,status_unavailable,,0", "honest,status_unavailable,,100", "honest,valid,,-1"})
    void onlineGuardOverTlsAgainstAHostileServer(String mode, String want, String name, long relayMs) throws Exception {
        assumeTrue(serverCtx != null, "openssl requis");
        try (SSLServerSocket ss = (SSLServerSocket) serverCtx.getServerSocketFactory().createServerSocket(0, 50,
                InetAddress.getLoopbackAddress())) {
            daemon(() -> {
                try {
                    GuardOnlineHostileTest.serve(ss.accept(), mode);
                } catch (Exception ignored) {
                    // closed
                }
            });
            int port = ss.getLocalPort();
            ServerSocket r = relayMs == 0 ? null : relay(port, Math.max(0, relayMs));
            if (r != null) port = r.getLocalPort();
            if (!"plain".equals(name)) System.setProperty("AMTHE_TLS_CA_PATH", dir.resolve("ca.pem").toString());
            if (name != null && !"plain".equals(name)) System.setProperty("AMTHE_TLS_SERVER_NAME", name);
            Guard g = new Guard(Signing.publicHexFromSeed(GuardOnlineHostileTest.SEED));
            g.online("127.0.0.1", port);
            g.onlineTimeoutMs = 2000;
            Token t = new Token();
            t.agent = "bot";
            t.auditHash = "sha256:" + "ab".repeat(32);
            t.signature = "00".repeat(64);
            long start = System.nanoTime();
            String got = g.liveStatus(t, true);
            long ms = (System.nanoTime() - start) / 1_000_000;
            if (r != null) r.close();
            assertTrue(ms < 4000, mode + " : " + got + " after " + ms + " ms (timeout 2 s)");
            assertEquals(want, got, mode + " " + name + " " + relayMs);
        }
    }
}
