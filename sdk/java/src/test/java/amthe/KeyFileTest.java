// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.HexFormat;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** Encrypted agent keys: the same files as Python, Node (TypeScript) and OpenSSL write. */
class KeyFileTest {
    @SuppressWarnings("unchecked")
    static Map<String, Object> vectors() throws Exception {
        return (Map<String, Object>) Tree.parseJson(Files.readString(Path.of("..", "typescript", "test", "encrypted_key_vectors.json")));
    }

    static String run(String... cmd) throws Exception {
        Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();
        String out = new String(p.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        assertEquals(0, p.waitFor(), out);
        return out;
    }

    @Test
    @SuppressWarnings("unchecked")
    void keysFromOtherSdksAreRead() throws Exception {
        Map<String, Object> v = vectors();
        byte[] pw = ((String) v.get("passphrase")).getBytes(StandardCharsets.UTF_8);
        Map<String, Object> keys = (Map<String, Object>) v.get("keys");
        assertTrue(keys.size() >= 4);
        for (Map.Entry<String, Object> e : keys.entrySet()) {
            byte[] pem = ((String) e.getValue()).getBytes(StandardCharsets.US_ASCII);
            assertEquals(v.get("seed"), HexFormat.of().formatHex(KeyFile.decrypt(pem, pw)), e.getKey());
            assertThrows(IOException.class, () -> KeyFile.decrypt(pem, "mauvaise".getBytes(StandardCharsets.UTF_8)), e.getKey());
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void agentKeyFilesEncryptedOrNot() throws Exception {
        Map<String, Object> v = vectors();
        String pass = (String) v.get("passphrase");
        Path dir = Files.createTempDirectory("amthe_java_keys_");
        try {
            Path py = dir.resolve("agent_py.key");
            Files.writeString(py, (String) ((Map<String, Object>) v.get("keys")).get("python"));
            System.setProperty("AMTHE_KEY_PASSPHRASE", "");
            System.setProperty("AMTHE_KEY_PASSPHRASE_FILE", "");
            assertThrows(KeyFile.EncryptedKeyException.class, () -> new Agent("py", py));
            Path pwFile = dir.resolve("pw");
            Files.writeString(pwFile, pass + "\n");
            System.setProperty("AMTHE_KEY_PASSPHRASE_FILE", pwFile.toString());
            assertEquals(v.get("public_key"), new Agent("py", py).publicKey);

            // A new key with a passphrase is written encrypted, mode 0600, and read back.
            System.setProperty("AMTHE_KEY_PASSPHRASE_FILE", "");
            System.setProperty("AMTHE_KEY_PASSPHRASE", pass);
            Path fresh = dir.resolve("agent_new.key");
            Agent a1 = new Agent("new", fresh);
            assertTrue(Files.readString(fresh).startsWith(KeyFile.ENCRYPTED));
            assertEquals(PosixFilePermissions.fromString("rw-------"), Files.getPosixFilePermissions(fresh));
            assertEquals(a1.publicKey, new Agent("new", fresh).publicKey);

            // Without a passphrase: the raw 32 bytes, as before.
            System.setProperty("AMTHE_KEY_PASSPHRASE", "");
            Path raw = dir.resolve("agent_raw.key");
            new Agent("raw", raw);
            assertEquals(32, Files.size(raw));

            // Node (TypeScript), OpenSSL and Python read the key Java wrote.
            byte[] seed = HexFormat.of().parseHex((String) v.get("seed"));
            Path javaPem = dir.resolve("java.pem");
            Files.write(javaPem, KeyFile.encrypt(seed, pass.getBytes(StandardCharsets.UTF_8)));
            // The passphrase goes through a file: without a UTF-8 locale, the JVM garbles non-ASCII arguments.
            Path pwo = dir.resolve("pwo");
            Files.writeString(pwo, pass);
            assertEquals(v.get("seed"), run("node", "-e", "const c=require('crypto'),fs=require('fs');const k=c.createPrivateKey({key:fs.readFileSync(process.argv[1]),format:'pem',passphrase:fs.readFileSync(process.argv[2],'utf8')});process.stdout.write(k.export({format:'der',type:'pkcs8'}).subarray(16).toString('hex'))", javaPem.toString(), pwo.toString()));
            assertTrue(run("openssl", "pkey", "-in", javaPem.toString(), "-passin", "file:" + pwo, "-noout", "-text").contains("ED25519"));
            String python = System.getenv("AMTHE_TEST_PYTHON");
            if (python != null && !python.isEmpty()) {
                assertEquals(v.get("seed"), run(python, "-c", "import sys\nfrom cryptography.hazmat.primitives import serialization as s\nk=s.load_pem_private_key(open(sys.argv[1],'rb').read(),password=open(sys.argv[2],'rb').read())\nprint(k.private_bytes(s.Encoding.Raw,s.PrivateFormat.Raw,s.NoEncryption()).hex(),end='')", javaPem.toString(), pwo.toString()));
            }
        } finally {
            System.clearProperty("AMTHE_KEY_PASSPHRASE");
            System.clearProperty("AMTHE_KEY_PASSPHRASE_FILE");
        }
    }
}
