#!/usr/bin/env python3
"""Generic deployer for the HH40V OpenWrt 25.12.5 Auto-APN, 8-Scenario Front LED, and WPS LTE suite.

Deploys files from ../router-files/ onto an Alcatel HH40V running OpenWrt, enables services,
runs shell syntax checks, and optionally applies ath79 performance tuning and Wi-Fi credentials
supplied strictly via CLI flags or interactive prompt (no hardcoded secrets).
"""

from __future__ import annotations

import argparse
import getpass
import os
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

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

REPO_ROOT = Path(__file__).resolve().parent.parent
ROUTER_FILES = REPO_ROOT / "router-files"

FILES_TO_DEPLOY = [
    ("etc/hh40v/apn_profiles.tsv", "/etc/hh40v/apn_profiles.tsv", False),
    ("usr/bin/hh40v-auto-apn", "/usr/bin/hh40v-auto-apn", True),
    ("usr/bin/hh40v-wps-lte", "/usr/bin/hh40v-wps-lte", True),
    ("usr/bin/hh40v-front-led", "/usr/bin/hh40v-front-led", True),
    ("etc/init.d/hh40v-apn", "/etc/init.d/hh40v-apn", True),
    ("etc/init.d/hh40v-front-led", "/etc/init.d/hh40v-front-led", True),
    ("etc/hotplug.d/usb/20-hh40v-apn", "/etc/hotplug.d/usb/20-hh40v-apn", True),
    ("etc/hotplug.d/iface/99-hh40v-lte", "/etc/hotplug.d/iface/99-hh40v-lte", True),
    ("etc/rc.button/wps", "/etc/rc.button/wps", True),
]


def tcp_open(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _askpass_env(password: str, tmp_dir: str) -> dict[str, str]:
    askpass = Path(tmp_dir) / "askpass.sh"
    escaped = password.replace("'", "'\\''")
    askpass.write_text(f"#!/bin/sh\nprintf '%s\\n' '{escaped}'\n", encoding="utf-8")
    os.chmod(askpass, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    env = os.environ.copy()
    env["SSH_ASKPASS"] = str(askpass)
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env["DISPLAY"] = ":0"
    return env


def run_ssh(
    host: str,
    password: str,
    remote_cmd: str,
    *,
    input_bytes: bytes | None = None,
    timeout: int = 30,
) -> str:
    with tempfile.TemporaryDirectory() as tmp_dir:
        env = _askpass_env(password, tmp_dir)
        res = subprocess.run(
            ["ssh", *OPENWRT_SSH_OPTS, f"root@{host}", remote_cmd],
            env=env,
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
            start_new_session=True,
        )
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"SSH rc={res.returncode}: {err}")
    return res.stdout.decode("utf-8", errors="replace")


def _uci_quote(value: str) -> str:
    return value.replace("'", "'\\''")


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy HH40V OpenWrt automation suite")
    parser.add_argument("--host", default="192.168.1.1", help="Router IP (default: 192.168.1.1)")
    parser.add_argument("--ssh-password", default=None, help="OpenWrt root password (or HH40_OPENWRT_PW)")
    parser.add_argument("--ssid", default=None, help="Optional Wi-Fi SSID to configure")
    parser.add_argument("--wifi-key", default=None, help="Optional WPA2 key (requires --ssid)")
    parser.add_argument("--country", default="DE", help="Wi-Fi regulatory domain (default: DE)")
    parser.add_argument(
        "--apply-tuning",
        action="store_true",
        help="Apply tested ath79 performance tuning (flow_offloading=1, cachesize=4000, legacy_rates=0)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate local files without touching router")
    args = parser.parse_args()

    for rel_src, _, _ in FILES_TO_DEPLOY:
        local_path = ROUTER_FILES / rel_src
        if not local_path.is_file():
            raise RuntimeError(f"Missing local asset: {local_path}")

    if args.wifi_key and not args.ssid:
        raise SystemExit("--wifi-key requires --ssid.")

    if args.dry_run:
        print(f"Router files OK ({len(FILES_TO_DEPLOY)} assets verified under {ROUTER_FILES}).")
        print(f"Target host: {args.host}, apply_tuning={args.apply_tuning}, ssid={args.ssid or '(unchanged)'}")
        return 0

    pw = args.ssh_password or os.environ.get("HH40_OPENWRT_PW") or getpass.getpass("OpenWrt root password: ")
    if not tcp_open(args.host, 22):
        raise RuntimeError(f"SSH unreachable on {args.host}:22")

    print("1. Creating target directories and uploading files...")
    run_ssh(
        args.host,
        pw,
        "mkdir -p /etc/hh40v /etc/init.d /etc/hotplug.d/usb /etc/hotplug.d/iface /etc/rc.button",
    )
    for rel_src, remote_dst, is_exec in FILES_TO_DEPLOY:
        data = (ROUTER_FILES / rel_src).read_bytes()
        chmod_part = f" && chmod +x {remote_dst}" if is_exec else ""
        run_ssh(args.host, pw, f"cat > {remote_dst}{chmod_part}", input_bytes=data)

    print("2. Checking shell syntax and enabling init services...")
    run_ssh(
        args.host,
        pw,
        "sh -n /usr/bin/hh40v-auto-apn && sh -n /usr/bin/hh40v-wps-lte "
        "&& sh -n /usr/bin/hh40v-front-led && sh -n /etc/rc.button/wps "
        "&& sh -n /etc/hotplug.d/iface/99-hh40v-lte && /etc/init.d/hh40v-apn enable "
        "&& /etc/init.d/hh40v-front-led enable",
    )

    if args.apply_tuning:
        print("3. Applying tested ath79 performance tuning...")
        tuning_cmd = """
uci set firewall.@defaults[0].flow_offloading='1'
uci set firewall.@defaults[0].flow_offloading_hw='0'
uci commit firewall
uci set dhcp.@dnsmasq[0].cachesize='4000'
uci commit dhcp
uci set wireless.radio0.legacy_rates='0'
uci commit wireless
if uci -q get adblock-fast.config >/dev/null 2>&1; then
    uci set adblock-fast.config.force_ip_family='4'
    uci commit adblock-fast
fi
/etc/init.d/firewall restart
/etc/init.d/dnsmasq restart
"""
        run_ssh(args.host, pw, tuning_cmd, timeout=45)

    if args.ssid:
        wifi_key = args.wifi_key or getpass.getpass(f"WPA2 key for '{args.ssid}': ")
        print(f"4. Updating Wi-Fi SSID='{args.ssid}', country='{args.country}'...")
        wifi_cmd = f"""
uci set wireless.radio0.country='{_uci_quote(args.country)}'
uci set wireless.default_radio0.ssid='{_uci_quote(args.ssid)}'
uci set wireless.default_radio0.encryption='psk2'
uci set wireless.default_radio0.key='{_uci_quote(wifi_key)}'
uci commit wireless
(sleep 2 && wifi reload) >/dev/null 2>&1 &
"""
        run_ssh(args.host, pw, wifi_cmd)

    print("5. Restarting hh40v-front-led service and printing status...")
    status_out = run_ssh(
        args.host,
        pw,
        "/etc/init.d/hh40v-front-led restart && sleep 3 && /usr/bin/hh40v-front-led status",
        timeout=30,
    )
    print(status_out.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
