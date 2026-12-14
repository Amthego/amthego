// SPDX-License-Identifier: Apache-2.0
package amthe

// Frozen references (2026-12-13), as in amthe_guard.py and guard.ts.
//
// An argument is often a REFERENCE (an invoice id, a path). The token binds
// the reference, not what it points to. Whoever prepares the call adds the
// hash of the resolved object under "$resolved"; the guard resolves again
// just before running and refuses if the object changed. Closed by default.

import (
	"crypto/sha256"
	"encoding/hex"
)

const (
	SnapshotKey     = "$resolved"
	SnapshotVersion = "amthe-snapshot-v1"
)

// Resolver returns the object a reference points to.
type Resolver func(ref any) (any, error)

// SnapshotSHA256: bytes as they are, text in UTF-8, anything else in
// canonical JSON. The kind is part of the hash. Same as Python and TypeScript.
func SnapshotSHA256(v any) (string, error) {
	var kind string
	var data []byte
	switch x := v.(type) {
	case []byte:
		kind, data = "bytes", x
	case string:
		kind, data = "text", []byte(x)
	default:
		c, err := CanonicalArgs(v)
		if err != nil {
			return "", err
		}
		kind, data = "json", c
	}
	h := sha256.New()
	h.Write([]byte(SnapshotVersion + "\n" + kind + "\n"))
	h.Write(data)
	return hex.EncodeToString(h.Sum(nil)), nil
}

func resolveOne(args map[string]any, name string, r Resolver) (string, error) {
	ref, ok := args[name]
	if !ok {
		return "", &Unauthorized{"snapshot_arg_missing:" + name}
	}
	obj, err := r(ref)
	if err != nil {
		return "", &Unauthorized{"snapshot_unavailable:" + name}
	}
	h, err := SnapshotSHA256(obj)
	if err != nil {
		return "", &Unauthorized{"snapshot_unavailable:" + name}
	}
	return h, nil
}

// WithSnapshots returns a copy of args with the hash of each referenced
// object, to bind in the token (AuthorizeOptions.Args).
func WithSnapshots(args map[string]any, resolvers map[string]Resolver) (map[string]any, error) {
	if len(resolvers) == 0 {
		return nil, &ArgsError{"no resolver"}
	}
	if _, ok := args[SnapshotKey]; ok {
		return nil, &ArgsError{SnapshotKey + " is reserved for hashes"}
	}
	snaps := map[string]any{}
	for name, r := range resolvers {
		h, err := resolveOne(args, name, r)
		if err != nil {
			return nil, err
		}
		snaps[name] = h
	}
	out := make(map[string]any, len(args)+1)
	for k, v := range args {
		out[k] = v
	}
	out[SnapshotKey] = snaps
	return out, nil
}

// WithoutSnapshots: the arguments the function receives.
func WithoutSnapshots(args map[string]any) map[string]any {
	out := make(map[string]any, len(args))
	for k, v := range args {
		if k != SnapshotKey {
			out[k] = v
		}
	}
	return out
}

// VerifySnapshots resolves each reference again and compares with the hash
// bound in the token. Unauthorized otherwise; a hash the guard cannot check
// is refused (snapshot_unexpected).
func VerifySnapshots(args map[string]any, resolvers map[string]Resolver) error {
	if len(resolvers) == 0 {
		return &ArgsError{"no resolver"}
	}
	raw, ok := args[SnapshotKey]
	if !ok {
		for name := range resolvers {
			return &Unauthorized{"snapshot_missing:" + name}
		}
	}
	snaps := map[string]string{}
	switch m := raw.(type) {
	case map[string]any:
		for k, v := range m {
			s, ok := v.(string)
			if !ok {
				return &Unauthorized{"snapshot_malformed"}
			}
			snaps[k] = s
		}
	case map[string]string:
		snaps = m
	default:
		return &Unauthorized{"snapshot_malformed"}
	}
	for name := range snaps {
		if _, ok := resolvers[name]; !ok {
			return &Unauthorized{"snapshot_unexpected:" + name}
		}
	}
	for name, r := range resolvers {
		want, ok := snaps[name]
		if !ok {
			return &Unauthorized{"snapshot_missing:" + name}
		}
		got, err := resolveOne(args, name, r)
		if err != nil {
			return err
		}
		if got != want {
			return &Unauthorized{"snapshot_changed:" + name}
		}
	}
	return nil
}
