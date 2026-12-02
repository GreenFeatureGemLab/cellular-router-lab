#!/usr/bin/env python3
"""Read-only OpenWrt system mirror & MTD flash backup utility for Alcatel LinkHub HH40V."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import stat
import subprocess
import tarfile
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OPENWRT_SSH_OPTS = [
    "-o",
    "UserKnownHostsFile=/dev/null",
    "-o",
    "StrictHostKeyChecking=no",
    "-o",
    "LogLevel=ERROR",
    "-o",
    "ConnectTimeout=10",
]

PARTITIONS_TO_DUMP = [
    ("mtd0", "u-boot", "openwrt_mtd0_u-boot.bin"),
    ("mtd1", "u-boot-env", "openwrt_mtd1_u-boot-env.bin"),
    ("mtd2", "oem", "openwrt_mtd2_oem.bin"),
    ("mtd3", "firmware", "openwrt_mtd3_firmware.bin"),
    ("mtd6", "rootfs_data", "openwrt_mtd6_rootfs_data.bin"),
    ("mtd7", "art", "openwrt_mtd7_art.bin"),
]


@dataclass
class PartitionRecord:
    mtd: str
    name: str
    filename: str
    expected_bytes: int
    actual_bytes: int
    router_md5: str
    local_md5: str
    local_sha256: str
    md5_status: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def parse_proc_mtd(proc_mtd_text: str) -> dict[str, tuple[int, str]]:
    """Return {mtdX: (size_bytes, partition_name)} from /proc/mtd output."""
    parsed: dict[str, tuple[int, str]] = {}
    pattern = re.compile(r'^(mtd\d+):\s+([0-9a-fA-F]+)\s+[0-9a-fA-F]+\s+"([^"]+)"')
    for line in proc_mtd_text.splitlines():
        match = pattern.match(line.strip())
        if match:
            mtd_id, hex_size, part_name = match.groups()
            parsed[mtd_id] = (int(hex_size, 16), part_name)
    return parsed


def _build_askpass_env(password: str, tmp_dir: str) -> dict[str, str]:
    askpass_path = Path(tmp_dir) / "askpass.sh"
    escaped = password.replace("'", "'\\''")
    askpass_path.write_text(f"#!/bin/sh\nprintf '%s\\n' '{escaped}'\n", encoding="utf-8")
    os.chmod(askpass_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    env = os.environ.copy()
    env["SSH_ASKPASS"] = str(askpass_path)
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env["DISPLAY"] = ":0"
    return env


def run_ssh_command(
    host: str,
    password: str,
    remote_cmd: str,
    *,
    binary: bool = False,
    timeout: int = 120,
) -> bytes | str:
    with tempfile.TemporaryDirectory() as tmp_dir:
        env = _build_askpass_env(password, tmp_dir)
        proc = subprocess.run(
            ["ssh", *OPENWRT_SSH_OPTS, f"root@{host}", remote_cmd],
            env=env,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"SSH command failed ({proc.returncode}): {remote_cmd}\n{stderr}")
    return proc.stdout if binary else proc.stdout.decode("utf-8", errors="replace")


def pull_live_mirror(host: str, password: str, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)

    proc_mtd_text = str(run_ssh_command(host, password, "cat /proc/mtd"))
    (output_dir / "openwrt_proc_mtd.txt").write_text(proc_mtd_text, encoding="utf-8")
    mtd_table = parse_proc_mtd(proc_mtd_text)

    apk_list = str(
        run_ssh_command(
            host,
            password,
            "if command -v apk >/dev/null 2>&1; then apk list -I; else opkg list-installed; fi",
        )
    )
    (output_dir / "openwrt_packages.txt").write_text(apk_list, encoding="utf-8")

    uci_dump = str(run_ssh_command(host, password, "uci export"))
    (output_dir / "openwrt_uci_export.txt").write_text(uci_dump, encoding="utf-8")

    sysupgrade_blob = run_ssh_command(host, password, "sysupgrade -b -", binary=True, timeout=60)
    assert isinstance(sysupgrade_blob, bytes)
    sysupgrade_path = output_dir / "openwrt_sysupgrade_backup.tar.gz"
    sysupgrade_path.write_bytes(sysupgrade_blob)
    with tarfile.open(sysupgrade_path, "r:gz") as sys_tf:
        member_count = len(sys_tf.getnames())

    partitions: list[PartitionRecord] = []
    for mtd_id, expected_label, filename in PARTITIONS_TO_DUMP:
        expected_bytes, detected_label = mtd_table[mtd_id]
        if detected_label != expected_label:
            raise RuntimeError(
                f"Partition mismatch on {mtd_id}: expected {expected_label}, got {detected_label}"
            )
        blk_idx = mtd_id.removeprefix("mtd")
        router_md5 = str(
            run_ssh_command(host, password, f"md5sum /dev/mtdblock{blk_idx} | awk '{{print $1}}'")
        ).strip()
        blob = run_ssh_command(
            host,
            password,
            f"dd if=/dev/mtdblock{blk_idx} bs=65536 2>/dev/null",
            binary=True,
            timeout=180,
        )
        assert isinstance(blob, bytes)
        if len(blob) != expected_bytes:
            raise RuntimeError(f"Size mismatch on {mtd_id}: {len(blob)} != {expected_bytes}")
        local_md5 = md5_bytes(blob)
        if router_md5 != local_md5:
            raise RuntimeError(f"MD5 mismatch on {mtd_id}: {router_md5} != {local_md5}")
        (output_dir / filename).write_bytes(blob)
        partitions.append(
            PartitionRecord(
                mtd=mtd_id,
                name=detected_label,
                filename=filename,
                expected_bytes=expected_bytes,
                actual_bytes=len(blob),
                router_md5=router_md5,
                local_md5=local_md5,
                local_sha256=sha256_bytes(blob),
                md5_status="EXACT_MATCH",
            )
        )

    manifest: dict[str, Any] = {
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": host,
        "sysupgrade_member_count": member_count,
        "partitions": [asdict(p) for p in partitions],
        "note": "Keep backups private (contains ART/MAC/Wi-Fi/SSH keys). Never clone mtd0/mtd1/mtd2/mtd7 onto another router.",
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only OpenWrt system & MTD backup for HH40V")
    parser.add_argument("--host", default="192.168.1.1", help="Router IP (default: 192.168.1.1)")
    parser.add_argument("--ssh-password", default=None, help="OpenWrt root password (or HH40_OPENWRT_PW)")
    parser.add_argument("--output-dir", default="./backups", help="Local backup directory (gitignored)")
    parser.add_argument("--dry-run", action="store_true", help="Run offline unit check")
    args = parser.parse_args()

    if args.dry_run:
        sample = 'mtd3: 00f00000 00010000 "firmware"\nmtd7: 00010000 00010000 "art"\n'
        parsed = parse_proc_mtd(sample)
        assert parsed["mtd3"] == (0x00F00000, "firmware")
        assert parsed["mtd7"] == (0x00010000, "art")
        print("DRY_RUN_OK=1")
        return 0

    pw = args.ssh_password or os.environ.get("HH40_OPENWRT_PW") or getpass.getpass("OpenWrt root password: ")
    result = pull_live_mirror(args.host, pw, Path(args.output_dir))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
