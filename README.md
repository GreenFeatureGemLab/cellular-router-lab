# Cellular Router Lab — Hardware & OpenWrt Engineering (`GreenFeatureGemLab`)

Hands-on embedded router reverse-engineering, **OpenWrt `25.12.5`** automation, macOS-safe backup tooling, dual-SoC hardware findings, and empirical benchmarks.

## Lab Modules

| Module | Device | Status | Highlights |
|---|---|---|---|
| **01 (Active)** | **Alcatel LinkHub HUB40 / HH40V** (`QCA9531` + `MDM9207`) | **Production & Verified** | OpenWrt `25.12.5`, Auto-APN (`--prepare`), 8-scenario LED & 45s failover daemon, WPS multi-click, `+113%` throughput tuning |
| **02 (Planned · Stage 1)** | **Askey `RTL0082VW`** (o2 HomeSpot 2) | **Upcoming Hardware Lab** | `EN751221` + `MDM9635` dual-SoC teardown, `3.3V` UART (`115200 8N1`), `bldr>` bootloader analysis |
| **03 (Planned · Stage 2)** | **Brovi / Huawei 5G CPE 5s** (`H153-381`) | **Upcoming Security Audit** | Balong 5000 + Gigahome Wi-Fi 6 teardown, `1.8V` UART capture, Secure Boot & API surface review |

---

# Module 01: Alcatel LinkHub HUB40 / HH40V (`OpenWrt 25.12.5`)

Production-tested **OpenWrt `25.12.5`** (`ath79/generic`) automation suite, macOS-safe backup tooling, dual-SoC hardware findings, and empirical optimization notes for the **Alcatel LinkHub HUB40 / HH40V** (tested on stock firmware `HH40_LI_02.00_09`, commonly sold as Congstar Homespot).

> **Project Website (GitHub Pages):** View the formatted showcase in [`docs/index.html`](docs/index.html) (`https://greenfeaturegemlab.github.io/cellular-router-lab/` once GitHub Pages is enabled for `main` → `/docs`).

---

## Why This Repository Exists

Getting vanilla OpenWrt onto the HH40V is only half the battle. In daily operation, three hardware quirks break standard setups:

1. **Dual-SoC split architecture (`QCA9531` + `MDM9207`):** OpenWrt runs on the `QCA9531`, while LTE and **most front-panel LEDs** sit behind the internal Qualcomm `MDM9207` RNDIS/AT modem (`192.168.225.1:2016`). Standard `/sys/class/leds` only controls `blue:wifi`.
2. **Alcatel RNDIS modem behavior (`1bbb:0196`):** QMI/MBIM are hidden; AT commands use `ttyUSB2` (`option1` binding). Re-applying an APN while the radio is active (`AT+CFUN=0 -> 1`) can reboot or stall the USB modem unless prepared cleanly during `AT+CFUN=4` standby.
3. **macOS BSD `tar` trap:** Patching `configure.bin` with standard macOS `tar` injects AppleDouble `._*` metadata files that break stock backup restores.

This repository packages clean, **sanitized, generic** scripts and empirically verified documentation for anyone running OpenWrt on the HH40V.

---

## System Architecture

```mermaid
flowchart LR
    WIFI["Travelmate Wi-Fi (Prio 1)"] --> QCA["QCA9531 · OpenWrt 25.12.5<br/>ath79/generic · flow_offloading=1"]
    WAN["Ethernet WAN eth0 (Prio 3)"] --> QCA
    QCA -- "usb0 (RNDIS) + ttyUSB (AT)<br/>TCP 192.168.225.1:2016 JSON-RPC" --> MDM["Qualcomm MDM9207 Modem<br/>1bbb:0196 · PMD9607 PMIC"]
    MDM -- "LTE Fallback (45s Timer)" --> CELL["Cellular Network"]
    MDM -- "jrd_diag_led_handle / ethWanStatus" --> LEDS["Front-Panel LEDs<br/>Power, Net R/B, 4x Signal, LAN, WAN"]
    WPS["WPS Button (gpio-528)"] --> QCA
```

---

## Key Features Implemented

| Component | Path in Repo | What It Does |
|---|---|---|
| **Auto-APN & Standby Prep** | [`router-files/usr/bin/hh40v-auto-apn`](router-files/usr/bin/hh40v-auto-apn) | Detects SIM MCC/MNC from IMSI, applies carrier + fallback APNs (`DE` & `MK` included), masks IMSI subscriber digits in logs/status, and supports `--prepare` (`AT+CFUN=4` staging without radio reboot). |
| **Multi-Click WPS Control** | [`router-files/usr/bin/hh40v-wps-lte`](router-files/usr/bin/hh40v-wps-lte) + [`etc/rc.button/wps`](router-files/etc/rc.button/wps) | Debounced `1×` (LTE toggle), `2×` (LED night mode), `3×` (Force-LTE metric 5 override), `4×` (reset to defaults), plus `≥3s` hold guard against accidental backpack presses. |
| **8-Scenario LED & Failover Daemon** | [`router-files/usr/bin/hh40v-front-led`](router-files/usr/bin/hh40v-front-led) | Persistent `socat` + FIFO stream to `192.168.225.1:2016`, syncs QCA Wi-Fi LED with MDM smallboard LEDs, runs 45s no-uplink LTE failover, polls RF non-blockingly every 6s. |
| **Zero-Reload Route Sync** | [`router-files/etc/hotplug.d/iface/99-hh40v-lte`](router-files/etc/hotplug.d/iface/99-hh40v-lte) | Updates `usb0` default route metrics (`5` vs `30`) on `ifup` without restarting `hostapd` or dropping Wi-Fi clients. |
| **macOS-Safe `configure.bin` Patcher** | [`tools/enable_sshd.py`](tools/enable_sshd.py) | Pure Python `tarfile` (`GNU_FORMAT`) patcher that excludes `._*` and `.DS_Store` files when enabling `dropbear`. |
| **Generic Suite Deployer** | [`tools/deploy_suite.py`](tools/deploy_suite.py) | Installs all router files via SSH (`--apply-tuning`, optional `--ssid`/`--wifi-key`, `--dry-run`, zero hardcoded secrets). |
| **Read-Only System Mirror Backup** | [`tools/mirror_backup.py`](tools/mirror_backup.py) | Backs up `sysupgrade`, package list, `uci export`, and `mtd0..mtd3/6/7` with router-vs-local MD5 + SHA-256 verification. |

---

## Verified Highlights & Benchmarks

* **Zero-Disconnect Failover:** Switching LTE on/off via WPS or failover keeps associated Wi-Fi stations connected (`0` disconnects) because `/etc/init.d/network reload` was eliminated in favor of `ip route replace` + hotplug hooks.
* **Modem Wake Reliability:** Switching from hot-reconfig (`AT+CFUN=0->1`) to `--prepare` in `AT+CFUN=4` achieved **`10/10 PASS` (`0` failures)** with **`15–17s`** total wake-to-IP latency.
* **Download Throughput (+113%):** Enabling nftables `flow_offloading=1` + `cachesize=4000` + `legacy_rates=0` doubled Wi-Fi client download speed from `782,623 B/s` to `1,669,121 B/s` in direct local tests.
* **Fork Reduction:** Replacing external binary calls with shell builtins and packet caching cut daemon forks from **`162` to `41` per 10s** (`~75%` reduction on the single-core `MIPS 24Kc` SoC).

Deep-dive measurements & hardware findings live in:
* [`docs/architecture-and-pmic.md`](docs/architecture-and-pmic.md)
* [`docs/led-and-button-matrix.md`](docs/led-and-button-matrix.md)
* [`docs/tuning-and-benchmarks.md`](docs/tuning-and-benchmarks.md)

---

## Quick Start (Generic Workflow)

### 0. Safety Rules Before Flashing Any Router
1. Verify `/proc/mtd` layout and pull a complete backup (`mtd0`–`mtd7` + `fw_printenv`) **before** writing flash.
2. **Never clone `mtd0`, `mtd1`, `mtd2`, or `mtd7` (`art`) across routers** — `art` holds per-device Wi-Fi calibration and MAC addresses.
3. Download official OpenWrt `25.12.5` (`ath79/generic`, `alcatel_hh40v-squashfs-factory.bin`) directly from upstream OpenWrt and verify SHA-256 checksums.

### 1. Enable SSH on Stock Firmware (macOS / Linux)
```bash
python3 tools/enable_sshd.py configure.bin configure_sshd.bin
```

### 2. Deploy the Automation Suite to OpenWrt (`192.168.1.1`)
```bash
# Dry-run check first:
python3 tools/deploy_suite.py --dry-run

# Deploy scripts + apply tested ath79 performance tuning:
python3 tools/deploy_suite.py --host 192.168.1.1 --apply-tuning
```
*(Prompts interactively for SSH password and optional `--ssid` / `--wifi-key`, or pass `HH40_OPENWRT_PW` via environment variable.)*

### 3. Pull a Verified Local Backup (Stays Private / Gitignored)
```bash
python3 tools/mirror_backup.py --host 192.168.1.1 --output-dir ./backups
```

---

## Privacy & Repository Hygiene

This public export intentionally **excludes** all router binaries, `/proc/mtd` dumps, `art` calibration partitions, SSH host keys, Wi-Fi PSKs, device MAC addresses, and raw IMSI subscriber IDs. See `.gitignore` for enforced exclusions.

## License

MIT — see [`LICENSE`](LICENSE).
