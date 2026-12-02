#!/usr/bin/env python3
"""Enable dropbear SSHD on Alcatel HH40V configuration backups.

Patched for macOS compatibility: uses Python's tarfile module (GNU_FORMAT,
excluding AppleDouble '._*' and '.DS_Store' entries) instead of external BSD tar.
"""

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile


def _is_macos_junk(name):
    base = os.path.basename(name)
    return base.startswith("._") or base == ".DS_Store"


def _safe_extract_tar_gz(archive_path, dest_dir):
    """Safely extract a .tar.gz archive, skipping macOS metadata entries."""
    dest_real = os.path.realpath(dest_dir)
    with tarfile.open(archive_path, "r:gz") as tf:
        members = []
        for member in tf.getmembers():
            if _is_macos_junk(member.name):
                continue
            target_path = os.path.realpath(os.path.join(dest_real, member.name))
            if target_path != dest_real and not target_path.startswith(dest_real + os.sep):
                raise ValueError(f"Unsafe path in archive: {member.name}")
            members.append(member)
        if hasattr(tarfile, "tar_filter"):
            tf.extractall(dest_real, members=members, filter="tar")
        else:
            tf.extractall(dest_real, members=members)


def _create_clean_tar_gz(archive_path, base_dir, entries, files_only=False):
    """Create a .tar.gz archive in GNU format without macOS metadata."""
    def _filter(tarinfo):
        if _is_macos_junk(tarinfo.name):
            return None
        tarinfo.uid = 0
        tarinfo.gid = 0
        tarinfo.uname = "root"
        tarinfo.gname = "root"
        return tarinfo

    with tarfile.open(archive_path, "w:gz", format=tarfile.GNU_FORMAT) as tf:
        for entry in entries:
            full_path = os.path.join(base_dir, entry)
            if files_only and os.path.isdir(full_path):
                for root, dirs, files in os.walk(full_path):
                    dirs.sort()
                    files.sort()
                    for fname in files:
                        fpath = os.path.join(root, fname)
                        rel = os.path.relpath(fpath, base_dir)
                        tf.add(fpath, arcname=rel, recursive=False, filter=_filter)
            else:
                tf.add(full_path, arcname=entry, recursive=True, filter=_filter)


class SSHEnabler(object):
    def __init__(self, filepath, directory, output_path=None):
        self.openssl = None
        self.filepath = filepath
        self.directory = directory
        self.output_path = output_path or (filepath + "_mod.bin")
        self.check_openssl()

    def decrypt_file(self):
        if not os.path.exists(self.filepath):
            print(f"Input file does not exist: {self.filepath}")
            return False
        if not self.openssl:
            print("Error: openssl executable not found in PATH")
            return False

        dec_tgz = os.path.join(self.directory, "decrypted.tar.gz")
        ret = subprocess.run([
            self.openssl, "aes-128-cbc", "-d", "-k", "oacgnahsnauyilil",
            "-base64", "-in", self.filepath, "-out", dec_tgz, "-md", "md5",
        ])
        if ret.returncode != 0:
            print("Error decrypting file")
            return False

        try:
            _safe_extract_tar_gz(dec_tgz, self.directory)
        except Exception as exc:
            print(f"Error extracting file: {exc}")
            return False

        cfg_bin = os.path.join(self.directory, "configure.bin")
        cfg_md5 = os.path.join(self.directory, "configure.md5")
        if not os.path.exists(cfg_bin):
            print("Extracted file configure.bin does not exist")
            return False
        os.remove(dec_tgz)

        with open(cfg_bin, "rb") as f:
            raw_cfg = f.read()
        if len(raw_cfg) < 45 or raw_cfg[0:24] != b"ALCATEL BACKUP FILE HEAD":
            print("Head does not start with ALCATEL BACKUP FILE HEAD")
            return False
        length, = struct.unpack(">H", raw_cfg[43:45])
        if len(raw_cfg) < 45 + length:
            print("Corrupt configure.bin: payload shorter than header length")
            return False

        head_prefix = raw_cfg[:43]
        backup_tgz = os.path.join(self.directory, "backup.tar.gz")
        with open(backup_tgz, "wb") as f:
            f.write(raw_cfg[45:45 + length])
        tail_bytes = raw_cfg[45 + length:]

        os.remove(cfg_bin)
        if os.path.exists(cfg_md5):
            os.remove(cfg_md5)

        try:
            _safe_extract_tar_gz(backup_tgz, self.directory)
        except Exception as exc:
            print(f"Error extracting backup.tar.gz: {exc}")
            return False

        backup_dir = os.path.join(self.directory, "backup_dir")
        sysconfig_tgz = os.path.join(backup_dir, "sysconfig.tar.gz")
        if not os.path.exists(sysconfig_tgz):
            print("sysconfig.tar.gz in backup file not found")
            return False
        os.remove(backup_tgz)

        try:
            _safe_extract_tar_gz(sysconfig_tgz, backup_dir)
        except Exception as exc:
            print(f"Error extracting sysconfig.tar.gz: {exc}")
            return False

        rc_local = os.path.join(backup_dir, "etc", "rc.local")
        if not os.path.exists(rc_local):
            print("rc.local not found")
            return False
        os.remove(rc_local)
        with open(rc_local, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Put your custom commands here that should be executed once\n")
            f.write("# the system init finished. By default this file does nothing.\n")
            f.write("\n")
            f.write("/etc/init.d/dropbear start\n")
            f.write("\n")
            f.write("exit 0\n")
        os.chmod(rc_local, 0o755)

        os.remove(sysconfig_tgz)
        _create_clean_tar_gz(sysconfig_tgz, backup_dir, ["etc"], files_only=True)
        shutil.rmtree(os.path.join(backup_dir, "etc"))

        _create_clean_tar_gz(backup_tgz, self.directory, ["backup_dir"])
        shutil.rmtree(backup_dir)

        with open(backup_tgz, "rb") as f:
            new_backup_bytes = f.read()
        os.remove(backup_tgz)

        if len(new_backup_bytes) > 65535:
            print(f"Error: backup.tar.gz too large ({len(new_backup_bytes)} bytes)")
            return False

        with open(cfg_bin, "wb") as f:
            f.write(head_prefix)
            f.write(struct.pack(">H", len(new_backup_bytes)))
            f.write(new_backup_bytes)
            f.write(tail_bytes)

        with open(cfg_bin, "rb") as f:
            md5 = hashlib.md5(f.read()).hexdigest()
        with open(cfg_md5, "w", encoding="utf-8", newline="\n") as f:
            f.write(md5 + "\n")

        _create_clean_tar_gz(dec_tgz, self.directory, ["configure.bin", "configure.md5"])
        ret = subprocess.run([
            self.openssl, "aes-128-cbc", "-e", "-k", "oacgnahsnauyilil",
            "-base64", "-in", dec_tgz, "-out", self.output_path, "-md", "md5",
        ])
        if ret.returncode != 0:
            print("Error encrypting output file")
            return False
        return True

    def which(self, program):
        def is_exe(fpath):
            return os.path.isfile(fpath) and os.access(fpath, os.X_OK)

        fpath, _ = os.path.split(program)
        if fpath:
            if is_exe(program):
                return program
        else:
            for path in os.environ.get("PATH", "").split(os.pathsep):
                path = path.strip('"')
                exe_file = os.path.join(path, program)
                if is_exe(exe_file):
                    return exe_file
        return None

    def check_openssl(self):
        self.openssl = self.which("openssl")
        if self.openssl:
            ret = subprocess.run(
                [self.openssl, "version"],
                stdout=subprocess.PIPE,
                universal_newlines=True,
            )
            if ret.returncode == 0:
                return ret.stdout.replace("\n", "")
        return False


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: enable_sshd.py configure.bin [output.bin]")
        sys.exit(1)

    out = sys.argv[2] if len(sys.argv) >= 3 else None
    with tempfile.TemporaryDirectory() as tempdir:
        enabler = SSHEnabler(sys.argv[1], tempdir, output_path=out)
        if not enabler.decrypt_file():
            sys.exit(1)
