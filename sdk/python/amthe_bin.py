#!/usr/bin/env python3
"""
amthe_bin.py -- le serveur AMTHE sans compiler Rust (2026-12-14).

`pip install amthego` installe le SDK Python, pas le serveur (`amthe_parser`,
en Rust). Avant, il fallait `cargo build` : une chaine Rust et deux minutes
et demie de compilation avant de voir quoi que ce soit. Ce module trouve le
serveur, ou le telecharge depuis la release GitHub de la MEME version que le
paquet, une seule fois :

    import amthe_bin
    path = amthe_bin.server_binary()      # Path vers amthe_parser

Ordre de recherche :
  1. `explicit`, puis la variable AMTHE_BINARY ;
  2. target/release et target/debug du depot (developpement) ;
  3. `amthe_parser` dans le PATH ;
  4. le cache ~/.amthego/bin/<version>/ (AMTHEGO_HOME pour le deplacer) ;
  5. le telechargement : l'archive de la release `v<version>` pour ce
     systeme, verifiee contre le SHA256SUMS de la release, puis seul le
     binaire est extrait dans le cache.

Systemes publies : Linux x86_64 et arm64, macOS arm64 et Intel (depuis
0.2.11), Windows x86_64. Ailleurs :
`cargo build --release --bin amthe_parser` et AMTHE_BINARY.

AMTHE_NO_DOWNLOAD=1 interdit le telechargement (machine sans reseau, ou
politique qui exige un binaire construit sur place). AMTHE_SERVER_VERSION
choisit une autre version que celle du paquet.

Limite : SHA256SUMS vient de la meme release que l'archive. Il detecte un
telechargement tronque ou corrompu, pas une release remplacee par quelqu'un
qui controle le depot. Pour ce cas, construisez le serveur vous-meme.
"""
import hashlib
import io
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = "Amthego/amthego"
SDK = Path(__file__).resolve().parent
EXE = "amthe_parser.exe" if os.name == "nt" else "amthe_parser"
# Taille maximale acceptee pour une archive : le binaire fait ~21 Mo.
MAX_ARCHIVE = 200 * 1024 * 1024


class BinaryError(RuntimeError):
    pass


def platform_tag(system=None, machine=None):
    """Nom de l'archive publiee pour ce systeme, ou None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if machine in ("amd64", "x86_64", "x64"):
        machine = "x86_64"
    elif machine in ("arm64", "aarch64"):
        machine = "arm64"
    tags = {("linux", "x86_64"): ("linux-x86_64", "tar.gz"),
            ("darwin", "arm64"): ("macos-arm64", "tar.gz"),
            ("linux", "arm64"): ("linux-arm64", "tar.gz"),
            ("darwin", "x86_64"): ("macos-x86_64", "tar.gz"),
            ("windows", "x86_64"): ("windows-x86_64", "zip")}
    return tags.get((system, machine))


def package_version():
    """Version du serveur a utiliser : AMTHE_SERVER_VERSION, sinon celle du
    paquet installe, sinon celle de pyproject.toml (depot)."""
    v = os.environ.get("AMTHE_SERVER_VERSION", "").strip().lstrip("v")
    if v:
        return v
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("amthego")
        except PackageNotFoundError:
            pass
    except ImportError:
        pass
    pyproject = SDK / "pyproject.toml"
    if pyproject.is_file():
        for line in pyproject.read_text().splitlines():
            if line.strip().startswith("version"):
                return line.split("=", 1)[1].strip().strip('"')
    raise BinaryError("unknown amthego version: set AMTHE_SERVER_VERSION")


def cache_dir(version):
    home = os.environ.get("AMTHEGO_HOME")
    base = Path(home) if home else Path.home() / ".amthego"
    return base / "bin" / version


def _usable(p):
    return p is not None and Path(p).is_file() and os.access(p, os.X_OK)


def find_local(explicit=None):
    """Un serveur deja present (options 1 a 4), ou None."""
    candidates = [explicit, os.environ.get("AMTHE_BINARY")]
    for repo in (SDK.parent.parent, Path.cwd()):
        candidates += [repo / "target" / "release" / EXE, repo / "target" / "debug" / EXE]
    candidates.append(shutil.which("amthe_parser"))
    for c in candidates:
        if _usable(c):
            return Path(c)
    try:
        cached = cache_dir(package_version()) / EXE
    except BinaryError:
        return None
    return cached if _usable(cached) else None


def _fetch(url, limit=MAX_ARCHIVE):
    req = urllib.request.Request(url, headers={"User-Agent": "amthego-installer"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise BinaryError(f"{url} not found (release not yet published for this version?)") from None
        raise BinaryError(f"{url}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise BinaryError(f"{url}: {e}") from None
    if len(data) > limit:
        raise BinaryError(f"{url}: archive too large")
    return data


def _expected_sha(sums, name):
    for line in sums.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    raise BinaryError(f"{name} missing from SHA256SUMS")


def _extract(archive, ext):
    """Le contenu du binaire, et rien d'autre (aucun chemin de l'archive
    n'est ecrit sur le disque)."""
    if ext == "zip":
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            for info in z.infolist():
                if Path(info.filename).name == EXE and not info.is_dir():
                    return z.read(info)
    else:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as t:
            for m in t.getmembers():
                if Path(m.name).name == EXE and m.isfile():
                    return t.extractfile(m).read()
    raise BinaryError(f"{EXE} missing from the archive")


# Signature Sigstore de SHA256SUMS (2026-12-22) : publiee a partir de 0.2.18
# par .github/workflows/release.yml (cosign sans cle). L'identite est epinglee :
# CE workflow, de CE depot, pour CE tag ; un fork qui signe ses propres
# versions ne passe pas.
SIGNED_FROM = (0, 2, 18)
OIDC_ISSUER = "https://token.actions.githubusercontent.com"


def _version_tuple(v):
    try:
        return tuple(int(x) for x in v.split("-")[0].split("."))
    except ValueError:
        return (0,)


def sigstore_identity(version):
    """L'identite du certificat attendue pour la version `version` (regexp cosign)."""
    import re
    return (r"^https://github\.com/" + re.escape(REPO) + r"/\.github/workflows/release\.yml@refs/tags/v"
            + re.escape(version) + "$")


def _which_cosign():
    import shutil
    return shutil.which("cosign")


def _check_sigstore(sums, base, version, quiet):
    """Verifie la signature Sigstore de SHA256SUMS avec cosign, s'il est la.

    AMTHE_SIGSTORE : `auto` (defaut) verifie si cosign est installe, previent
    sinon ; `require` refuse sans cosign ou sans signature ; `off` ne verifie pas.
    A partir de 0.2.18, une version sans signature est refusee (sauf `off`).
    """
    mode = os.environ.get("AMTHE_SIGSTORE", "auto").strip().lower() or "auto"
    if mode not in ("auto", "require", "off"):
        raise BinaryError(f"AMTHE_SIGSTORE={mode}: auto, require or off")
    if mode == "off":
        return
    signed = _version_tuple(version) >= SIGNED_FROM
    try:
        bundle = _fetch(f"{base}/SHA256SUMS.sigstore.json", limit=1024 * 1024)
    except BinaryError as e:
        if signed or mode == "require":
            raise BinaryError(f"no Sigstore signature for SHA256SUMS ({e}); set AMTHE_SIGSTORE=off to skip it") from None
        return
    cosign = _which_cosign()
    if cosign is None:
        if mode == "require":
            raise BinaryError("cosign not found: cannot check the Sigstore signature (AMTHE_SIGSTORE=require)")
        if not quiet:
            print("amthego: cosign not found, the Sigstore signature of SHA256SUMS is not checked "
                  "(SHA256SUMS only). Install cosign, or set AMTHE_SIGSTORE=require to refuse.",
                  file=sys.stderr, flush=True)
        return
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "SHA256SUMS").write_bytes(sums)
        (Path(d) / "bundle.json").write_bytes(bundle)
        try:
            r = subprocess.run([cosign, "verify-blob", str(Path(d) / "SHA256SUMS"), "--bundle", str(Path(d) / "bundle.json"),
                                "--certificate-identity-regexp", sigstore_identity(version),
                                "--certificate-oidc-issuer", OIDC_ISSUER],
                               capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise BinaryError(f"cosign failed: {e}") from None
    if r.returncode != 0:
        raise BinaryError("Sigstore signature of SHA256SUMS refused: " + (r.stderr or r.stdout).strip()[-500:])


def download(version=None, quiet=False):
    """Telecharge, verifie et installe le serveur dans le cache. Rend son chemin."""
    if os.environ.get("AMTHE_NO_DOWNLOAD", "").strip() in ("1", "true", "yes"):
        raise BinaryError("download disabled (AMTHE_NO_DOWNLOAD)")
    version = version or package_version()
    tag = platform_tag()
    if tag is None:
        raise BinaryError(f"no published server for {platform.system()} {platform.machine()}")
    suffix, ext = tag
    name = f"amthe_parser-{version}-{suffix}.{ext}"
    base = f"https://github.com/{REPO}/releases/download/v{version}"
    if not quiet:
        print(f"amthego: downloading the server {version} ({suffix}), once...", file=sys.stderr, flush=True)
    sums = _fetch(f"{base}/SHA256SUMS", limit=1024 * 1024)
    _check_sigstore(sums, base, version, quiet)
    want = _expected_sha(sums, name)
    archive = _fetch(f"{base}/{name}")
    got = hashlib.sha256(archive).hexdigest()
    if got != want:
        raise BinaryError(f"{name}: checksum {got} differs from SHA256SUMS ({want})")
    binary = _extract(archive, ext)
    dest_dir = cache_dir(version)
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest_dir, prefix=".amthe_parser.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(binary)
        os.chmod(tmp, 0o755)
        dest = dest_dir / EXE
        os.replace(tmp, dest)            # atomique : deux processus a la fois ne se genent pas
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    if not quiet:
        print(f"amthego: server installed in {dest}", file=sys.stderr, flush=True)
    return dest


def server_binary(explicit=None, quiet=False):
    """Chemin du serveur : present (voir l'ordre en tete du module), sinon
    telecharge. BinaryError si ni l'un ni l'autre n'est possible."""
    found = find_local(explicit)
    if found:
        return found
    if explicit:
        raise BinaryError(f"{explicit}: not found or not executable")
    try:
        return download(quiet=quiet)
    except BinaryError as e:
        raise BinaryError(f"AMTHE server not found, and {e}. Build it: cargo build --release "
                          "--bin amthe_parser (in the repository), then AMTHE_BINARY=<path>.") from None


def main(argv=None):
    """`amthe install-server`: download the server and print its path."""
    import argparse
    ap = argparse.ArgumentParser(prog="amthe install-server", description=main.__doc__)
    ap.add_argument("--version", help="server version (default: the package's)")
    ap.add_argument("--force", action="store_true", help="download again even if the server is already there")
    a = ap.parse_args(argv)
    try:
        path = download(a.version) if (a.force or a.version) else server_binary()
    except BinaryError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
