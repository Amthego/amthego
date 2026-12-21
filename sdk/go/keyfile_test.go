// SPDX-License-Identifier: Apache-2.0
package amthe

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

type keyVectors struct {
	Seed       string            `json:"seed"`
	Passphrase string            `json:"passphrase"`
	PublicKey  string            `json:"public_key"`
	Keys       map[string]string `json:"keys"`
}

func loadKeyVectors(t *testing.T) keyVectors {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "typescript", "test", "encrypted_key_vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v keyVectors
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestEncryptedKeysFromOtherSDKs(t *testing.T) {
	v := loadKeyVectors(t)
	if len(v.Keys) < 4 {
		t.Fatalf("%d cles seulement", len(v.Keys))
	}
	for name, pemText := range v.Keys {
		seed, err := DecryptPrivateKey([]byte(pemText), []byte(v.Passphrase))
		if err != nil || hex.EncodeToString(seed) != v.Seed {
			t.Fatalf("%s : %v %x", name, err, seed)
		}
		if _, err := DecryptPrivateKey([]byte(pemText), []byte("mauvaise")); err == nil {
			t.Fatalf("%s : mauvaise phrase acceptee", name)
		}
	}
}

func TestAgentEncryptedKeyFile(t *testing.T) {
	v := loadKeyVectors(t)
	dir := t.TempDir()
	t.Setenv("AMTHE_KEY_PASSPHRASE", "")
	t.Setenv("AMTHE_KEY_PASSPHRASE_FILE", "")

	// A key written by Python: refused without a passphrase, read with it.
	py := filepath.Join(dir, "agent_py.key")
	if err := os.WriteFile(py, []byte(v.Keys["python"]), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := NewAgent("py", py); !errors.Is(err, ErrKeyEncrypted) {
		t.Fatalf("cle chiffree lue sans phrase : %v", err)
	}
	pw := filepath.Join(dir, "pw")
	_ = os.WriteFile(pw, []byte(v.Passphrase+"\n"), 0o600)
	t.Setenv("AMTHE_KEY_PASSPHRASE_FILE", pw)
	a, err := NewAgent("py", py)
	if err != nil || a.PublicKey != v.PublicKey {
		t.Fatalf("%v %s", err, a.PublicKey)
	}

	// A new key with a passphrase is written encrypted, and read back.
	t.Setenv("AMTHE_KEY_PASSPHRASE_FILE", "")
	t.Setenv("AMTHE_KEY_PASSPHRASE", v.Passphrase)
	fresh := filepath.Join(dir, "agent_new.key")
	a1, err := NewAgent("new", fresh)
	if err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(fresh)
	if string(data[:len(encryptedPEM)]) != encryptedPEM {
		t.Fatal("nouvelle cle ecrite en clair")
	}
	if st, _ := os.Stat(fresh); st.Mode().Perm() != 0o600 {
		t.Fatalf("droits %v", st.Mode().Perm())
	}
	a2, err := NewAgent("new", fresh)
	if err != nil || a2.PublicKey != a1.PublicKey {
		t.Fatalf("relue : %v", err)
	}

	// Python and Node (TypeScript) read the key Go wrote.
	seed, _ := hex.DecodeString(v.Seed)
	out, err := EncryptPrivateKey(seed, []byte(v.Passphrase))
	if err != nil {
		t.Fatal(err)
	}
	goPem := filepath.Join(dir, "go.pem")
	_ = os.WriteFile(goPem, out, 0o600)
	if node, err := exec.LookPath("node"); err == nil {
		got, err := exec.Command(node, "-e", `const c=require("crypto");const k=c.createPrivateKey({key:require("fs").readFileSync(process.argv[1]),format:"pem",passphrase:process.argv[2]});process.stdout.write(k.export({format:"der",type:"pkcs8"}).subarray(16).toString("hex"))`, goPem, v.Passphrase).Output()
		if err != nil || string(got) != v.Seed {
			t.Fatalf("Node ne relit pas la cle Go : %v %s", err, got)
		}
	}
	if py := os.Getenv("AMTHE_TEST_PYTHON"); py != "" {
		got, err := exec.Command(py, "-c", `import sys
from cryptography.hazmat.primitives import serialization as s
k=s.load_pem_private_key(open(sys.argv[1],"rb").read(),password=sys.argv[2].encode())
print(k.private_bytes(s.Encoding.Raw,s.PrivateFormat.Raw,s.NoEncryption()).hex(),end="")`, goPem, v.Passphrase).Output()
		if err != nil || string(got) != v.Seed {
			t.Fatalf("Python ne relit pas la cle Go : %v %s", err, got)
		}
	}
}
