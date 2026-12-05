#!/usr/bin/env python3
"""Build Labcontainers Windows Server images from pinned evaluation media.

Every release is described by versions.json. Media is downloaded once into a
cache, checked against its pinned size and SHA256, and its Microsoft
Authenticode signatures are verified before Packer may boot it.

    build.py media 2025                 fetch and verify installation media
    build.py media 2022 --from FILE     seed the cache from a local copy
    build.py build 2025                 Packer, then the docker image
    build.py qualify 2022 2025          build, then boot each in TestLiveWindows

Requires docker, packer, qemu with KVM, and go. Uses only the standard library.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MANIFEST = json.loads((HERE / "versions.json").read_text())
CACHE = Path(os.environ.get("LABCONTAINERS_CACHE")
             or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "labcontainers")
BUILD_LINE = re.compile(r"LABCONTAINERS_OS_BUILD=(\d+\.\d+)")


def log(message):
    print(f"[windows-server] {message}", file=sys.stderr, flush=True)


def run(argv, **kwargs):
    log("$ " + " ".join(str(a) for a in argv))
    return subprocess.run([str(a) for a in argv], check=True, **kwargs)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(16 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def check_file(path, size, digest):
    actual = path.stat().st_size
    if actual != size:
        raise SystemExit(f"{path}: size {actual}, expected {size}")
    actual = sha256(path)
    if actual != digest:
        raise SystemExit(f"{path}: sha256 {actual}, expected {digest}")


def fetch(url, dest, size, digest, source=None):
    """Place a pinned file at dest, downloading over HTTPS or copying source."""
    if dest.exists():
        check_file(dest, size, digest)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    if source:
        run(["cp", "--reflink=auto", Path(source).resolve(), partial])
    else:
        run(["curl", "-fL", "--proto-redir", "=https", "--retry", "5", "-C", "-",
             "-A", "labcontainers-image-builder", "-o", partial, url])
    check_file(partial, size, digest)
    partial.rename(dest)
    return dest


def toolbox():
    """Build the pinned verification toolbox, tagged by its own content."""
    context = HERE / "media"
    digest = hashlib.sha256()
    for name in sorted(p.name for p in context.iterdir()):
        digest.update(name.encode() + b"\0" + (context / name).read_bytes())
    tag = f"labcontainers/windows-media-verify:{digest.hexdigest()[:16]}"
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode != 0:
        run(["docker", "build", "-t", tag, context])
    return tag


def user():
    return f"{os.getuid()}:{os.getgid()}"


def microsoft_roots():
    directory = CACHE / "microsoft-roots"
    for root in MANIFEST["microsoft_roots"]:
        path = directory / f"{root['sha256']}.crt"
        if not path.exists():
            directory.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".partial")
            run(["curl", "-fsSL", "--retry", "5", "-o", partial, root["url"]])
            if sha256(partial) != root["sha256"]:
                partial.unlink()
                raise SystemExit(f"{root['name']} from {root['url']} does not match its pin")
            partial.rename(path)
    return directory


def media(version, source=None):
    spec = MANIFEST["versions"][version]
    iso = fetch(spec["iso_url"], CACHE / "windows-iso" / version / spec["iso_file"],
                spec["iso_size"], spec["iso_sha256"], source)
    log(f"{iso.name}: size and sha256 match ({spec['sha256_source']})")
    tool = toolbox()
    stamp = iso.with_name(iso.name + ".verified.json")
    if stamp.exists():
        previous = json.loads(stamp.read_text())
        if previous.get("iso_sha256") == spec["iso_sha256"] and previous.get("toolbox") == tool:
            log(f"Authenticode verification already recorded in {stamp}")
            return iso
    roots = microsoft_roots()
    scratch = CACHE / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    result = run(["docker", "run", "--rm", "--user", user(),
                  "-e", "TMPDIR=/work", "-v", f"{scratch}:/work",
                  "-v", f"{iso}:/media.iso:ro", "-v", f"{roots}:/roots:ro",
                  "-e", "ROOT_SHA256S=" + " ".join(r["sha256"] for r in MANIFEST["microsoft_roots"]),
                  "-e", f"IMAGE_NAME={spec['image_name']}", "-e", f"IMAGE_VERSION={spec['image_version']}",
                  tool], stdout=subprocess.PIPE, text=True)
    sys.stderr.write(result.stdout)
    if not result.stdout.rstrip().endswith("VERIFIED"):
        raise SystemExit("media verification did not complete")
    stamp.write_text(json.dumps({"iso_sha256": spec["iso_sha256"], "toolbox": tool,
                                 "report": result.stdout.splitlines()}, indent=1) + "\n")
    return iso


def virtio_win():
    spec = MANIFEST["virtio_win"]
    base = CACHE / "virtio-win"
    iso = fetch(spec["url"], base / spec["file"], spec["size"], spec["sha256"])
    extracted = base / spec["version"]
    if not (extracted / ".complete").exists():
        shutil.rmtree(extracted, ignore_errors=True)
        extracted.mkdir(parents=True)
        run(["docker", "run", "--rm", "--user", user(), "--network", "none",
             "-v", f"{iso}:/virtio.iso:ro", "-v", f"{extracted}:/out",
             "--entrypoint", "7z", toolbox(), "x", "-y", "-o/out", "/virtio.iso"],
            stdout=subprocess.DEVNULL)
        (extracted / ".complete").touch()
    return extracted


def windows_password():
    """Use the caller's password, else a generated one kept only in the cache."""
    if os.environ.get("LABCONTAINERS_WINDOWS_PASSWORD"):
        return os.environ["LABCONTAINERS_WINDOWS_PASSWORD"]
    path = CACHE / "windows-password"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        alphabet = string.ascii_letters + string.digits + "-_.!"
        while True:
            password = "".join(secrets.choice(alphabet) for _ in range(24))
            if all(any(c in group for c in password) for group in
                   (string.ascii_lowercase, string.ascii_uppercase, string.digits, "-_.!")):
                break
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(password)
        log(f"generated a build password in {path}")
    return path.read_text().strip()


def revision():
    head = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", REPO, "status", "--porcelain"], check=True,
                           capture_output=True, text=True).stdout.strip()
    return head + ("-dirty" if dirty else "")


def packer(version, iso, virtio, cpus, memory):
    spec = MANIFEST["versions"][version]
    output = CACHE / "packer" / f"windows-server-{version}"
    shutil.rmtree(output, ignore_errors=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PKR_VAR_windows_password=windows_password())
    run(["packer", "init", "."], cwd=HERE / "packer", env=env)
    argv = ["packer", "build", "-on-error=abort", "-color=false",
            "-var", f"windows_version={version}", "-var", f"image_name={spec['image_name']}",
            "-var", f"virtio_os={spec['virtio_os']}", "-var", f"iso_url={iso}",
            "-var", f"iso_checksum=sha256:{spec['iso_sha256']}",
            "-var", f"virtio_win_directory={virtio}", "-var", f"output_directory={output}",
            "-var", f"cpus={cpus}", "-var", f"memory={memory}", "."]
    log("$ " + " ".join(argv))
    build = None
    logfile = CACHE / "packer" / f"windows-server-{version}.log"
    with open(logfile, "w") as record:
        process = subprocess.Popen(argv, cwd=HERE / "packer", env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        for line in process.stdout:
            record.write(line)
            sys.stderr.write(line)
            if match := BUILD_LINE.search(line):
                build = match.group(1)
        if process.wait() != 0:
            raise SystemExit(f"packer failed; log in {logfile}")
    if not build:
        raise SystemExit(f"packer did not report LABCONTAINERS_OS_BUILD; log in {logfile}")
    return output / f"windows-server-{version}-labcontainers.qcow2", build


def build(version, tag=None, source=None, cpus=4, memory=8192):
    spec = MANIFEST["versions"][version]
    iso = media(version, source)
    virtio = virtio_win()
    rev = revision()
    disk, os_build = packer(version, iso, virtio, cpus, memory)
    run(["go", "build", "-trimpath", "-o", HERE / "labcontainers-guest", "./cmd/labcontainers-guest"],
        cwd=REPO, env=dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="amd64"))
    tag = tag or f"labcontainers/windows-server-{version}:{os_build}-{rev[:12]}"
    run(["docker", "build", "--target", "image",
         "--build-context", f"labcontainers-common={REPO / 'images' / 'common'}",
         "--build-context", f"labcontainers-disk={disk.parent}",
         "--build-arg", f"IMAGE={disk.name}", "--build-arg", f"WINDOWS_VERSION={version}",
         "--build-arg", f"OS_BUILD={os_build}", "--build-arg", f"ISO_SHA256={spec['iso_sha256']}",
         "--build-arg", f"VIRTIO_WIN_VERSION={MANIFEST['virtio_win']['version']}",
         "--build-arg", f"SOURCE_REVISION={rev}", "-t", tag, HERE])
    image_id = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", tag], check=True,
                              capture_output=True, text=True).stdout.strip()
    print(json.dumps({"version": version, "tag": tag, "id": image_id, "build": os_build}), flush=True)
    return tag, os_build


def qualify(version, tag, os_build):
    labd = REPO / "bin" / "labd"
    if not labd.exists():
        raise SystemExit("run make build first")
    started = time.monotonic()
    run(["go", "test", "./pkg/client", "-run", "^TestLiveWindows$", "-count=1", "-v", "-timeout=25m"],
        cwd=REPO, env=dict(os.environ, LABCONTAINERS_WINDOWS_LIVE="1", LABCONTAINERS_WINDOWS_IMAGE=tag,
                           LABCONTAINERS_WINDOWS_EXPECT_BUILD=os_build))
    log(f"windows-server-{version} {tag} qualified in {time.monotonic() - started:.0f}s")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("media", "build", "qualify"):
        command = commands.add_parser(name)
        command.add_argument("versions", nargs="+", choices=sorted(MANIFEST["versions"]))
        command.add_argument("--from", dest="source", help="seed the ISO cache from this local file")
        if name != "media":
            command.add_argument("--tag", help="image tag (default: labcontainers/windows-server-VERSION:BUILD.UBR-REVISION)")
            command.add_argument("--cpus", type=int, default=4)
            command.add_argument("--memory", type=int, default=8192, help="build VM memory in MiB")
    args = parser.parse_args()
    if (args.source or getattr(args, "tag", None)) and len(args.versions) != 1:
        parser.error("--from and --tag apply to a single version")
    for version in args.versions:
        if args.command == "media":
            print(media(version, args.source))
            continue
        tag, os_build = build(version, args.tag, args.source, args.cpus, args.memory)
        if args.command == "qualify":
            qualify(version, tag, os_build)


if __name__ == "__main__":
    main()
