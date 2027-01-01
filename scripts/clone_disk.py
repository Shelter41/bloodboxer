"""Disk-backed variant of the network clone fixture. Only use trusted test images."""
import hashlib
import json
import os
import shutil
import subprocess


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(root, directory, elastic=False):
    tree = directory / "tree"
    tree.mkdir()
    disk = directory / "source.img"
    subprocess.run(["tar", "--no-same-owner", "-xzf", root / "ubuntu.tar.gz"], cwd=tree, check=True)
    def install(source, name):
        subprocess.run(["install", "-m755", root / source, tree / "usr/sbin" / name], check=True)

    if elastic:
        install("tests/checkpoint-init.sh", "init")
        install("memory-reporter", "memory-reporter")
        install("clone-disk-init", "clone-init")
    else:
        install("clone-disk-init", "init")
    subprocess.run(["mkfs.ext4", "-q", "-F", "-d", tree, disk, "256M"], check=True, stdout=subprocess.DEVNULL)
    shutil.rmtree(tree)
    return dict(drive_id="rootfs", path_on_host=str(disk), is_root_device=True, is_read_only=False)


def provision(binary, reference, mode, source, target):
    if mode == "reflink" and not reference:
        subprocess.run([binary, "clone-disk", source, target], check=True, timeout=20)
        return
    # Firecracker takes a host-provisioned raw disk. Use the same Linux
    # sharing mechanism and include both synchronization points in the timer.
    if target.exists():
        raise FileExistsError(target)
    flag = "--reflink=always" if mode == "reflink" else "--reflink=never"
    subprocess.run(["cp", flag, source, target], check=True, timeout=20)
    target.chmod(0o600)
    with target.open("rb") as disk:
        os.fdatasync(disk.fileno())
    parent = os.open(target.parent, os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def capture(api, sock, directory, binary, reference, mode):
    source = directory / "source.img"
    template = directory / "template.img"
    if reference or mode == "copy":
        provision(binary, reference, mode, source, template)
    else:
        request = dict(drive_id="rootfs", path_on_host=str(template))
        api(sock, "/snapshot/disk", dict(request, drive_id="unknown"), status=400)
        # Replacing the path must not redirect a capture away from the
        # descriptor the VMM actually paused.
        held = directory / "held.img"
        source.rename(held)
        try:
            source.write_bytes(bytes(512))
            api(sock, "/snapshot/disk", request)
            api(sock, "/snapshot/disk", request, status=400)
            if digest(template) != digest(held):
                raise RuntimeError("paused capture differs from the active disk")
        finally:
            held.replace(source)
    template.chmod(0o400)
    if mode == "reflink" and not allocation(template)["shared_kib"]:
        raise RuntimeError("template has no shared extents")


def allocation(path):
    # st_blocks charges shared blocks to every clone. FIEMAP distinguishes
    # referenced data from extents allocated exclusively to one image.
    report = subprocess.check_output(["filefrag", "-v", "-b4096", path], text=True,
                                     env={**os.environ, "LC_ALL": "C"})
    shared = private = 0
    for line in report.splitlines():
        fields = line.split(":")
        if not fields[0].strip().isdigit():
            continue
        length = int(fields[3]) * 4
        if "shared" in line:
            shared += length
        else:
            private += length
    if not shared + private:
        raise RuntimeError("no allocated disk extents reported")
    return dict(shared_kib=shared, private_kib=private)


def verify(target, identity):
    # Inspect the ext4 image out of band after shutdown. The guest page
    # cache alone cannot prove that the correct clone received the write.
    result = subprocess.run(["debugfs", "-R", "cat /clone-id", target],
                          capture_output=True, check=True, timeout=10)
    if not result.stdout:
        raise RuntimeError(result.stderr)
    if json.loads(result.stdout) != identity:
        raise RuntimeError("persisted identity belongs to another clone")
    sizes = allocation(target)
    target.unlink()
    return sizes
