// SPDX-License-Identifier: Apache-2.0
package amthe

// Encrypted agent key files (2026-12-21), the same format as the Python and
// TypeScript SDKs: PEM "ENCRYPTED PRIVATE KEY" (PKCS#8, PBES2 with
// PBKDF2-HMAC-SHA256 and AES-256-CBC), with the passphrase from
// AMTHE_KEY_PASSPHRASE or the file AMTHE_KEY_PASSPHRASE_FILE. Without a
// passphrase the file holds the raw 32-byte key, mode 0600. Standard library
// only.

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/sha512"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/asn1"
	"encoding/pem"
	"errors"
	"fmt"
	"hash"
	"os"
	"path/filepath"
	"strings"
)

const encryptedPEM = "-----BEGIN ENCRYPTED PRIVATE KEY-----"

// KeyIterations is the PBKDF2 iteration count used when writing, the same as
// the Python (cryptography) and TypeScript (Node) SDKs.
const KeyIterations = 2048

var (
	oidPBES2      = asn1.ObjectIdentifier{1, 2, 840, 113549, 1, 5, 13}
	oidPBKDF2     = asn1.ObjectIdentifier{1, 2, 840, 113549, 1, 5, 12}
	oidHMACSHA1   = asn1.ObjectIdentifier{1, 2, 840, 113549, 2, 7}
	oidHMACSHA256 = asn1.ObjectIdentifier{1, 2, 840, 113549, 2, 9}
	oidHMACSHA512 = asn1.ObjectIdentifier{1, 2, 840, 113549, 2, 11}
	oidAES128CBC  = asn1.ObjectIdentifier{2, 16, 840, 1, 101, 3, 4, 1, 2}
	oidAES192CBC  = asn1.ObjectIdentifier{2, 16, 840, 1, 101, 3, 4, 1, 22}
	oidAES256CBC  = asn1.ObjectIdentifier{2, 16, 840, 1, 101, 3, 4, 1, 42}
)

type encryptedKeyInfo struct {
	Algo pkix.AlgorithmIdentifier
	Data []byte
}

type pbes2Params struct {
	KDF pkix.AlgorithmIdentifier
	Enc pkix.AlgorithmIdentifier
}

type pbkdf2Params struct {
	Salt   []byte
	Iter   int
	KeyLen int                      `asn1:"optional"`
	PRF    pkix.AlgorithmIdentifier `asn1:"optional"`
}

// ErrKeyEncrypted is returned for an encrypted key file without a passphrase.
var ErrKeyEncrypted = errors.New("cle chiffree : definir AMTHE_KEY_PASSPHRASE ou AMTHE_KEY_PASSPHRASE_FILE")

// KeyPassphrase is AMTHE_KEY_PASSPHRASE, or the content of the file
// AMTHE_KEY_PASSPHRASE_FILE (surrounding spaces removed); nil: no passphrase.
func KeyPassphrase() ([]byte, error) {
	if p := os.Getenv("AMTHE_KEY_PASSPHRASE"); p != "" {
		return []byte(p), nil
	}
	f := os.Getenv("AMTHE_KEY_PASSPHRASE_FILE")
	if f == "" {
		return nil, nil
	}
	if strings.HasPrefix(f, "~/") {
		if home, err := os.UserHomeDir(); err == nil {
			f = filepath.Join(home, f[2:])
		}
	}
	b, err := os.ReadFile(f)
	if err != nil {
		return nil, err
	}
	p := strings.TrimSpace(string(b))
	if p == "" {
		return nil, nil
	}
	return []byte(p), nil
}

func pbkdf2(h func() hash.Hash, password, salt []byte, iter, keyLen int) []byte {
	prf := hmac.New(h, password)
	out := make([]byte, 0, keyLen)
	for block := uint32(1); len(out) < keyLen; block++ {
		prf.Reset()
		prf.Write(salt)
		prf.Write([]byte{byte(block >> 24), byte(block >> 16), byte(block >> 8), byte(block)})
		u := prf.Sum(nil)
		t := append([]byte(nil), u...)
		for i := 1; i < iter; i++ {
			prf.Reset()
			prf.Write(u)
			u = prf.Sum(u[:0])
			for j := range t {
				t[j] ^= u[j]
			}
		}
		out = append(out, t...)
	}
	return out[:keyLen]
}

// DecryptPrivateKey reads an encrypted PEM PKCS#8 Ed25519 key and returns its
// 32-byte seed.
func DecryptPrivateKey(data, passphrase []byte) ([]byte, error) {
	block, _ := pem.Decode(data)
	if block == nil || block.Type != "ENCRYPTED PRIVATE KEY" {
		return nil, errors.New("PEM « ENCRYPTED PRIVATE KEY » attendu")
	}
	var info encryptedKeyInfo
	if rest, err := asn1.Unmarshal(block.Bytes, &info); err != nil || len(rest) != 0 {
		return nil, errors.New("cle chiffree illisible")
	}
	if !info.Algo.Algorithm.Equal(oidPBES2) {
		return nil, fmt.Errorf("chiffrement non pris en charge : %v (PBES2 attendu)", info.Algo.Algorithm)
	}
	var params pbes2Params
	if _, err := asn1.Unmarshal(info.Algo.Parameters.FullBytes, &params); err != nil {
		return nil, errors.New("parametres PBES2 illisibles")
	}
	if !params.KDF.Algorithm.Equal(oidPBKDF2) {
		return nil, fmt.Errorf("derivation non prise en charge : %v (PBKDF2 attendu)", params.KDF.Algorithm)
	}
	var kdf pbkdf2Params
	if _, err := asn1.Unmarshal(params.KDF.Parameters.FullBytes, &kdf); err != nil {
		return nil, errors.New("parametres PBKDF2 illisibles")
	}
	h := sha1.New
	switch {
	case len(kdf.PRF.Algorithm) == 0 || kdf.PRF.Algorithm.Equal(oidHMACSHA1):
	case kdf.PRF.Algorithm.Equal(oidHMACSHA256):
		h = sha256.New
	case kdf.PRF.Algorithm.Equal(oidHMACSHA512):
		h = sha512.New
	default:
		return nil, fmt.Errorf("PBKDF2 : fonction non prise en charge : %v", kdf.PRF.Algorithm)
	}
	keyLen := map[string]int{oidAES128CBC.String(): 16, oidAES192CBC.String(): 24, oidAES256CBC.String(): 32}[params.Enc.Algorithm.String()]
	if keyLen == 0 {
		return nil, fmt.Errorf("chiffrement non pris en charge : %v (AES-CBC attendu)", params.Enc.Algorithm)
	}
	if kdf.Iter < 1 || kdf.Iter > 10_000_000 {
		return nil, errors.New("PBKDF2 : nombre d'iterations invalide")
	}
	var iv []byte
	if _, err := asn1.Unmarshal(params.Enc.Parameters.FullBytes, &iv); err != nil || len(iv) != aes.BlockSize {
		return nil, errors.New("vecteur d'initialisation illisible")
	}
	if len(info.Data) == 0 || len(info.Data)%aes.BlockSize != 0 {
		return nil, errors.New("donnees chiffrees illisibles")
	}
	c, err := aes.NewCipher(pbkdf2(h, passphrase, kdf.Salt, kdf.Iter, keyLen))
	if err != nil {
		return nil, err
	}
	plain := make([]byte, len(info.Data))
	cipher.NewCBCDecrypter(c, iv).CryptBlocks(plain, info.Data)
	pad := int(plain[len(plain)-1])
	if pad < 1 || pad > aes.BlockSize || !bytes.Equal(plain[len(plain)-pad:], bytes.Repeat([]byte{byte(pad)}, pad)) {
		return nil, errors.New("phrase secrete refusee")
	}
	key, err := x509.ParsePKCS8PrivateKey(plain[:len(plain)-pad])
	if err != nil {
		return nil, errors.New("phrase secrete refusee")
	}
	ed, ok := key.(ed25519.PrivateKey)
	if !ok {
		return nil, errors.New("pas une cle Ed25519")
	}
	return ed.Seed(), nil
}

// EncryptPrivateKey writes a 32-byte Ed25519 seed as encrypted PEM PKCS#8
// (PBES2, PBKDF2-HMAC-SHA256, AES-256-CBC), readable by the Python and
// TypeScript SDKs and by OpenSSL.
func EncryptPrivateKey(seed, passphrase []byte) ([]byte, error) {
	if len(seed) != ed25519.SeedSize {
		return nil, errors.New("32 octets attendus")
	}
	der, err := x509.MarshalPKCS8PrivateKey(ed25519.NewKeyFromSeed(seed))
	if err != nil {
		return nil, err
	}
	salt := make([]byte, 16)
	iv := make([]byte, aes.BlockSize)
	if _, err := rand.Read(salt); err != nil {
		return nil, err
	}
	if _, err := rand.Read(iv); err != nil {
		return nil, err
	}
	c, err := aes.NewCipher(pbkdf2(sha256.New, passphrase, salt, KeyIterations, 32))
	if err != nil {
		return nil, err
	}
	pad := aes.BlockSize - len(der)%aes.BlockSize
	plain := append(der, bytes.Repeat([]byte{byte(pad)}, pad)...)
	enc := make([]byte, len(plain))
	cipher.NewCBCEncrypter(c, iv).CryptBlocks(enc, plain)

	raw := func(v any) asn1.RawValue {
		b, _ := asn1.Marshal(v)
		return asn1.RawValue{FullBytes: b}
	}
	kdf := pbkdf2Params{Salt: salt, Iter: KeyIterations, PRF: pkix.AlgorithmIdentifier{Algorithm: oidHMACSHA256, Parameters: asn1.NullRawValue}}
	params := pbes2Params{
		KDF: pkix.AlgorithmIdentifier{Algorithm: oidPBKDF2, Parameters: raw(kdf)},
		Enc: pkix.AlgorithmIdentifier{Algorithm: oidAES256CBC, Parameters: raw(iv)},
	}
	info := encryptedKeyInfo{Algo: pkix.AlgorithmIdentifier{Algorithm: oidPBES2, Parameters: raw(params)}, Data: enc}
	b, err := asn1.Marshal(info)
	if err != nil {
		return nil, err
	}
	return pem.EncodeToMemory(&pem.Block{Type: "ENCRYPTED PRIVATE KEY", Bytes: b}), nil
}

// ReadPrivateKeyFile returns the 32-byte seed of an agent key file, raw or
// encrypted (then with KeyPassphrase).
func ReadPrivateKeyFile(file string) ([]byte, error) {
	data, err := os.ReadFile(file)
	if err != nil {
		return nil, err
	}
	if st, e := os.Stat(file); e == nil && st.Mode().Perm()&0o077 != 0 {
		_ = os.Chmod(file, 0o600)
	}
	if bytes.HasPrefix(data, []byte(encryptedPEM)) {
		pass, err := KeyPassphrase()
		if err != nil {
			return nil, err
		}
		if pass == nil {
			return nil, fmt.Errorf("%s : %w", file, ErrKeyEncrypted)
		}
		seed, err := DecryptPrivateKey(data, pass)
		if err != nil {
			return nil, fmt.Errorf("%s : %w", file, err)
		}
		return seed, nil
	}
	if len(data) != ed25519.SeedSize {
		return nil, fmt.Errorf("%s : 32 octets attendus", file)
	}
	return data, nil
}

// EncodePrivateKey is what a new key file holds: encrypted with KeyPassphrase
// if one is set, else the raw 32 bytes.
func EncodePrivateKey(seed []byte) ([]byte, error) {
	pass, err := KeyPassphrase()
	if err != nil {
		return nil, err
	}
	if pass == nil {
		return append([]byte(nil), seed...), nil
	}
	return EncryptPrivateKey(seed, pass)
}
