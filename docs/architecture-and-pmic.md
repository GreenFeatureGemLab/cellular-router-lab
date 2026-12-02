# Architecture, Modem Interfaces & PMIC Limits

Notes from reverse-engineering and running **OpenWrt `25.12.5`** (`Linux 6.12.94`, `mips_24kc`) on the **Alcatel LinkHub HUB40 / HH40V**.

---

## 1. Dual-SoC Split Hardware

| Subsystem | Chip / Platform | Role | Interface to Peer |
|---|---|---|---|
| **Router Core** | Qualcomm Atheros `QCA9531` (`MIPS 24Kc`) | Runs OpenWrt `25.12.5`, 2.4 GHz Wi-Fi AP/STA (`phy0`), Ethernet switch (`eth0` WAN, `eth1` LAN bridge) | USB 2.0 Host (`usb0` RNDIS + serial `ttyUSB*`) |
| **Cellular Modem** | Qualcomm `MDM9207` (`1bbb:0196`) | LTE baseband, RNDIS gateway (`192.168.225.1`), JSON-RPC LED/control socket on `TCP:2016` | USB Device (`usb0` + 3 serial functions) |
| **Power / PMIC** | Qualcomm `PMD9607` | Modem power sequencing and physical front Power-button hardware reset timer | Direct hardware lines (not exposed to OpenWrt) |

### Memory & Flash Footprint (OpenWrt `25.12.5`)
- `/rom`: `4.3 MB` SquashFS (`100%` read-only)
- `/overlay` (`mtd6` `rootfs_data`): `7.9 MB` (`~7.5 MB` free after full suite)
- `/tmp` (`tmpfs`): `59.0 MB`

---

## 2. Modem USB Enumeration (`1bbb:0196`)

Unlike pure QMI/MBIM USB sticks, Alcatel's `MDM9207` firmware exposes RNDIS + vendor serial interfaces:
- `1-1:1.0` / `1.1`: RNDIS Ethernet (`usb0`, subnet `192.168.225.0/24`)
- `ttyUSB0`: Qualcomm `DIAG`
- `ttyUSB1`: Vendor class `ff/42/01`
- `ttyUSB2` (`1-1:1.4`): AT command port (dynamically bound via `1bbb 0196 > /sys/bus/usb-serial/drivers/option1/new_id` when needed)

### Critical AT Finding (`--prepare` Pattern)
Running `AT+CGDCONT` / `AT$QCPDPP` and immediately forcing `AT+CFUN=0 -> AT+CFUN=1` while reconfiguring can cause USB resets or 35s registration timeouts on some carriers. Staging APN/auth inside `AT+CFUN=4` (`hh40v-auto-apn --prepare`) before bringing the radio online (`AT+CFUN=1`) yielded **10/10 zero-reboot wakes**.

---

## 3. Smallboard LED Protocol (`192.168.225.1:2016`)

Only `blue:wifi` (`ath9k-phy0` / `blue:wifi`) is driven directly via OpenWrt `/sys/class/leds`.
The front-panel **Power**, **Network (Red/Blue)**, **4× Signal Bars**, **Front LAN**, and **Front WAN** LEDs live behind the modem's daemon listening on `192.168.225.1:2016`:

- Framing: 44-byte binary `"pack"` header (including 16-bit big-endian total packet length at bytes `6..7`) followed by JSON-RPC `2.0`.
- Methods used by `hh40v-front-led`:
  - `jrd_diag_led_handle` (`cmd`: `255,<LED_ID>` / `0,<LED_ID>` for `power`, `LED_NET_B_76`, `LED_NET_R_74`, `LED_SIG_B1_77`, `LED_SIG_B2_78`, `LED_SIG_B3_75`, `LED_SIG_B3_79`)
  - `ethWanStatus` (`ethlan_status`, `ethwan_status` — note: toggling `ethWanStatus` packet-for-packet on every tick interferes with explicit red network LED states, so `hh40v-front-led` tracks `last_lan`/`last_wan` and transmits only on state transitions!)

---

## 4. Physical Buttons & PMIC Limits

In the HH40V OpenWrt devicetree, only two buttons exist as Linux GPIOs:
- **`wps`**: `gpio-528` (handled cleanly via `/etc/rc.button/wps`)
- **`reset`**: `gpio-529`

The **front Power button** is wired directly to the `PMD9607` PMIC hardware timer outside OpenWrt's visibility:
- Holding `~3s` cuts rail power independently of software state (observed cleanly recovering with cold boot).
- Holding `~1.5s` boots the hardware back up cleanly (`S22hh40v-front-led` starts the daemon early at boot).
- Standard battery/thermal/ADC telemetry (`hwmon`, `thermal`, `power_supply`, `AT+CBC` returning `2,0`) is unpopulated by OEM hardware design.

---

## 5. macOS Backup Patching (`enable_sshd.py`)

Stock backup `configure.bin` archives are OpenSSL `aes-128-cbc` (`-md md5`) encrypted `.tar.gz` containers wrapped around a `ALCATEL BACKUP FILE HEAD` + uint16 length header + MD5 sidecar.
Standard macOS BSD `tar` embeds `._*` AppleDouble resource-fork files that break stock restoration. [`tools/enable_sshd.py`](../tools/enable_sshd.py) uses Python's `tarfile` with `tarfile.GNU_FORMAT` and filters out `._*` and `.DS_Store` entries deterministically.
