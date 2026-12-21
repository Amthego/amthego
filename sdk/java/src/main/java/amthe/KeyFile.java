// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * Encrypted agent key files (2026-12-21), the same format as the Python and TypeScript SDKs: PEM
 * "ENCRYPTED PRIVATE KEY" (PKCS#8, PBES2 with PBKDF2-HMAC-SHA256 and AES-256-CBC), with the
 * passphrase from AMTHE_KEY_PASSPHRASE or the file AMTHE_KEY_PASSPHRASE_FILE. Without a passphrase
 * the file holds the raw 32-byte key. No dependency.
 */
public final class KeyFile {
    private KeyFile() {}

    static final String ENCRYPTED = "-----BEGIN ENCRYPTED PRIVATE KEY-----";
    /** PBKDF2 iterations when writing, the same as the Python (cryptography) and TypeScript (Node) SDKs. */
    public static final int ITERATIONS = 2048;

    static final String PBES2 = "1.2.840.113549.1.5.13", PBKDF2 = "1.2.840.113549.1.5.12";
    static final String HMAC_SHA1 = "1.2.840.113549.2.7", HMAC_SHA256 = "1.2.840.113549.2.9", HMAC_SHA512 = "1.2.840.113549.2.11";
    static final String AES128 = "2.16.840.1.101.3.4.1.2", AES192 = "2.16.840.1.101.3.4.1.22", AES256 = "2.16.840.1.101.3.4.1.42";
    static final String ED25519 = "1.3.101.112";

    /** An encrypted key file without a passphrase. */
    public static final class EncryptedKeyException extends IOException {
        public EncryptedKeyException(Path file) {
            super(file + " est chiffree : definir AMTHE_KEY_PASSPHRASE ou AMTHE_KEY_PASSPHRASE_FILE");
        }
    }

    /** AMTHE_KEY_PASSPHRASE, or the content of AMTHE_KEY_PASSPHRASE_FILE (trimmed); null: none. */
    public static byte[] passphrase() throws IOException {
        String p = Agent.setting("AMTHE_KEY_PASSPHRASE");
        if (p != null && !p.isEmpty()) return p.getBytes(StandardCharsets.UTF_8);
        String f = Agent.setting("AMTHE_KEY_PASSPHRASE_FILE");
        if (f == null || f.isEmpty()) return null;
        if (f.startsWith("~/")) f = System.getProperty("user.home") + f.substring(1);
        String t = Files.readString(Path.of(f), StandardCharsets.UTF_8).strip();
        return t.isEmpty() ? null : t.getBytes(StandardCharsets.UTF_8);
    }

    // ------------------------------------------------------------ DER

    /** One DER element: tag, and its content. */
    record Der(int tag, byte[] content) {
        List<Der> children() throws IOException {
            List<Der> out = new ArrayList<>();
            int[] pos = {0};
            while (pos[0] < content.length) out.add(read(content, pos));
            return out;
        }

        String oid() throws IOException {
            if (tag != 0x06 || content.length == 0) throw new IOException("OID attendu");
            StringBuilder b = new StringBuilder();
            b.append(Math.min((content[0] & 0xff) / 40, 2)).append('.').append((content[0] & 0xff) - 40 * Math.min((content[0] & 0xff) / 40, 2));
            long v = 0;
            for (int i = 1; i < content.length; i++) {
                v = (v << 7) | (content[i] & 0x7f);
                if ((content[i] & 0x80) == 0) {
                    b.append('.').append(v);
                    v = 0;
                }
            }
            return b.toString();
        }

        int integer() throws IOException {
            if (tag != 0x02 || content.length == 0 || content.length > 4) throw new IOException("entier attendu");
            int v = content[0];
            for (int i = 1; i < content.length; i++) v = (v << 8) | (content[i] & 0xff);
            return v;
        }
    }

    static Der read(byte[] b, int[] pos) throws IOException {
        if (pos[0] + 2 > b.length) throw new IOException("DER tronque");
        int tag = b[pos[0]++] & 0xff;
        int len = b[pos[0]++] & 0xff;
        if (len >= 0x80) {
            int n = len & 0x7f;
            if (n == 0 || n > 3 || pos[0] + n > b.length) throw new IOException("longueur DER invalide");
            len = 0;
            for (int i = 0; i < n; i++) len = (len << 8) | (b[pos[0]++] & 0xff);
        }
        if (len > b.length - pos[0]) throw new IOException("DER tronque");
        byte[] c = Arrays.copyOfRange(b, pos[0], pos[0] + len);
        pos[0] += len;
        return new Der(tag, c);
    }

    static Der parse(byte[] b) throws IOException {
        int[] pos = {0};
        Der d = read(b, pos);
        if (pos[0] != b.length) throw new IOException("texte en trop apres le DER");
        return d;
    }

    static byte[] tlv(int tag, byte[]... parts) {
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        for (byte[] p : parts) body.writeBytes(p);
        int n = body.size();
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(tag);
        if (n < 0x80) out.write(n);
        else if (n < 0x100) {
            out.write(0x81);
            out.write(n);
        } else {
            out.write(0x82);
            out.write(n >> 8);
            out.write(n & 0xff);
        }
        out.writeBytes(body.toByteArray());
        return out.toByteArray();
    }

    static byte[] oid(String dotted) {
        String[] p = dotted.split("\\.");
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(Integer.parseInt(p[0]) * 40 + Integer.parseInt(p[1]));
        for (int i = 2; i < p.length; i++) {
            long v = Long.parseLong(p[i]);
            int shift = 63 - Long.numberOfLeadingZeros(v | 1);
            for (int s = (shift / 7) * 7; s > 0; s -= 7) out.write((int) (((v >> s) & 0x7f) | 0x80));
            out.write((int) (v & 0x7f));
        }
        return tlv(0x06, out.toByteArray());
    }

    static byte[] integer(int v) {
        byte[] b = java.math.BigInteger.valueOf(v).toByteArray();
        return tlv(0x02, b);
    }

    // ------------------------------------------------------------ PBKDF2 and AES

    static byte[] pbkdf2(String mac, byte[] password, byte[] salt, int iterations, int keyLen) throws GeneralSecurityException {
        if (password.length == 0) throw new GeneralSecurityException("phrase secrete vide");
        Mac prf = Mac.getInstance(mac);
        prf.init(new SecretKeySpec(password, mac));
        byte[] out = new byte[keyLen];
        int done = 0;
        for (int block = 1; done < keyLen; block++) {
            prf.update(salt);
            prf.update(new byte[] {(byte) (block >>> 24), (byte) (block >>> 16), (byte) (block >>> 8), (byte) block});
            byte[] u = prf.doFinal();
            byte[] t = u.clone();
            for (int i = 1; i < iterations; i++) {
                u = prf.doFinal(u);
                for (int j = 0; j < t.length; j++) t[j] ^= u[j];
            }
            int n = Math.min(t.length, keyLen - done);
            System.arraycopy(t, 0, out, done, n);
            done += n;
        }
        return out;
    }

    static byte[] pemBody(String text, String type) throws IOException {
        String begin = "-----BEGIN " + type + "-----", end = "-----END " + type + "-----";
        int a = text.indexOf(begin), b = text.indexOf(end);
        if (a < 0 || b < a) throw new IOException("PEM « " + type + " » attendu");
        try {
            return Base64.getMimeDecoder().decode(text.substring(a + begin.length(), b));
        } catch (IllegalArgumentException e) {
            throw new IOException("PEM illisible");
        }
    }

    /** The 32-byte seed of an encrypted PEM PKCS#8 Ed25519 key. */
    public static byte[] decrypt(byte[] pem, byte[] passphrase) throws IOException {
        List<Der> info = parse(pemBody(new String(pem, StandardCharsets.US_ASCII), "ENCRYPTED PRIVATE KEY")).children();
        if (info.size() != 2 || info.get(1).tag() != 0x04) throw new IOException("cle chiffree illisible");
        List<Der> algo = info.get(0).children();
        if (!algo.get(0).oid().equals(PBES2)) throw new IOException("chiffrement non pris en charge (PBES2 attendu)");
        List<Der> params = algo.get(1).children();
        List<Der> kdf = params.get(0).children(), enc = params.get(1).children();
        if (!kdf.get(0).oid().equals(PBKDF2)) throw new IOException("derivation non prise en charge (PBKDF2 attendu)");
        List<Der> k = kdf.get(1).children();
        byte[] salt = k.get(0).content();
        int iterations = k.get(1).integer();
        String mac = "HmacSHA1";
        for (Der d : k.subList(2, k.size())) {
            if (d.tag() != 0x30) continue;
            String prf = d.children().get(0).oid();
            mac = switch (prf) {
                case HMAC_SHA1 -> "HmacSHA1";
                case HMAC_SHA256 -> "HmacSHA256";
                case HMAC_SHA512 -> "HmacSHA512";
                default -> throw new IOException("PBKDF2 : fonction non prise en charge : " + prf);
            };
        }
        int keyLen = switch (enc.get(0).oid()) {
            case AES128 -> 16;
            case AES192 -> 24;
            case AES256 -> 32;
            default -> throw new IOException("chiffrement non pris en charge (AES-CBC attendu)");
        };
        byte[] iv = enc.get(1).content();
        byte[] data = info.get(1).content();
        if (iterations < 1 || iterations > 10_000_000) throw new IOException("PBKDF2 : nombre d'iterations invalide");
        if (iv.length != 16 || data.length == 0 || data.length % 16 != 0) throw new IOException("donnees chiffrees illisibles");
        byte[] plain;
        try {
            Cipher c = Cipher.getInstance("AES/CBC/NoPadding");
            c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(pbkdf2(mac, passphrase, salt, iterations, keyLen), "AES"), new IvParameterSpec(iv));
            plain = c.doFinal(data);
        } catch (GeneralSecurityException e) {
            throw new IOException("dechiffrement impossible : " + e.getMessage());
        }
        int pad = plain[plain.length - 1] & 0xff;
        boolean ok = pad >= 1 && pad <= 16;
        for (int i = 0; ok && i < pad; i++) ok = (plain[plain.length - 1 - i] & 0xff) == pad;
        if (!ok) throw new IOException("phrase secrete refusee");
        try {
            return seedOf(Arrays.copyOf(plain, plain.length - pad));
        } catch (IOException | RuntimeException e) {
            throw new IOException("phrase secrete refusee");
        }
    }

    /** The seed of an unencrypted PKCS#8 Ed25519 key (version 1 or 2). */
    static byte[] seedOf(byte[] pkcs8) throws IOException {
        List<Der> p = parse(pkcs8).children();
        if (p.size() < 3 || !p.get(1).children().get(0).oid().equals(ED25519)) throw new IOException("pas une cle Ed25519");
        Der inner = parse(p.get(2).content());
        if (inner.tag() != 0x04 || inner.content().length != 32) throw new IOException("pas une cle Ed25519");
        return inner.content();
    }

    /** A 32-byte seed as encrypted PEM PKCS#8 (PBES2, PBKDF2-HMAC-SHA256, AES-256-CBC), readable by Python, Node and OpenSSL. */
    public static byte[] encrypt(byte[] seed, byte[] passphrase) throws IOException {
        if (seed.length != 32) throw new IOException("32 octets attendus");
        byte[] pkcs8 = tlv(0x30, integer(0), tlv(0x30, oid(ED25519)), tlv(0x04, tlv(0x04, seed)));
        SecureRandom r = new SecureRandom();
        byte[] salt = new byte[16], iv = new byte[16];
        r.nextBytes(salt);
        r.nextBytes(iv);
        byte[] enc;
        try {
            Cipher c = Cipher.getInstance("AES/CBC/PKCS5Padding");
            c.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(pbkdf2("HmacSHA256", passphrase, salt, ITERATIONS, 32), "AES"), new IvParameterSpec(iv));
            enc = c.doFinal(pkcs8);
        } catch (GeneralSecurityException e) {
            throw new IOException(e);
        }
        byte[] kdf = tlv(0x30, oid(PBKDF2), tlv(0x30, tlv(0x04, salt), integer(ITERATIONS), tlv(0x30, oid(HMAC_SHA256), new byte[] {5, 0})));
        byte[] cipher = tlv(0x30, oid(AES256), tlv(0x04, iv));
        byte[] der = tlv(0x30, tlv(0x30, oid(PBES2), tlv(0x30, kdf, cipher)), tlv(0x04, enc));
        String b64 = Base64.getMimeEncoder(64, new byte[] {'\n'}).encodeToString(der);
        return ("-----BEGIN ENCRYPTED PRIVATE KEY-----\n" + b64 + "\n-----END ENCRYPTED PRIVATE KEY-----\n").getBytes(StandardCharsets.US_ASCII);
    }

    /** The seed of an agent key file, raw or encrypted (then with {@link #passphrase()}). */
    public static byte[] read(Path file) throws IOException {
        byte[] data = Files.readAllBytes(file);
        if (data.length >= ENCRYPTED.length()
                && MessageDigest.isEqual(Arrays.copyOf(data, ENCRYPTED.length()), ENCRYPTED.getBytes(StandardCharsets.US_ASCII))) {
            byte[] pw = passphrase();
            if (pw == null) throw new EncryptedKeyException(file);
            try {
                return decrypt(data, pw);
            } catch (IOException e) {
                throw new IOException(file + " : " + e.getMessage(), e);
            }
        }
        if (data.length != 32) throw new IOException(file + " : 32 octets attendus");
        return data;
    }

    /** What a new key file holds: encrypted with {@link #passphrase()} if one is set, else the raw 32 bytes. */
    public static byte[] encode(byte[] seed) throws IOException {
        byte[] pw = passphrase();
        return pw == null ? seed.clone() : encrypt(seed, pw);
    }
}
