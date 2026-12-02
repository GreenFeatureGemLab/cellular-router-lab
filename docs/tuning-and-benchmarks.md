# Tuning & Verified Benchmarks (HH40V / `ath79`)

All measurements below were collected directly on an Alcatel HH40V running **OpenWrt `25.12.5`** (`mips_24kc`) before and after optimization.

---

## 1. Throughput & Latency Tuning (`ath79` / `QCA9531`)

Because the `QCA9531` is a single-core 650 MHz MIPS CPU without hardware NAT (`flow_offloading_hw=0`), **software nftables flow offloading** plus clean Wi-Fi/DNS settings produce huge real-world gains:

| Setting | Value Applied | Why It Helps |
|---|---|---|
| `firewall.@defaults[0].flow_offloading` | `'1'` | Bypasses full Netfilter traversal for established flows via nftables `flowtable ft`. |
| `firewall.@defaults[0].flow_offloading_hw` | `'0'` | Hardware offload unsupported on `QCA9531` switch. |
| `wireless.radio0.legacy_rates` | `'0'` | Disables slow 802.11b management/beacon rates, freeing airtime on 2.4 GHz. |
| `dhcp.@dnsmasq[0].cachesize` | `'4000'` | Cuts upstream DNS round-trips on high-latency cellular/travel Wi-Fi links. |
| `adblock-fast.config.force_ip_family` | `'4'` | Avoids dual-stack download duplication when operating IPv4-only. |
| Unused heavy services (`sqm`, `packet_steering`, `cron`) | Disabled | Eliminates single-core softirq contention & unnecessary background CPU overhead. |

### Observed Client Speed Benchmark (Wi-Fi Client Download)
- **Before tuning:** `782,623 B/s`
- **After tuning:** `1,669,121 B/s` (**`+113%` improvement**)

---

## 2. Shell Daemon Optimization (`hh40v-front-led`)

Running external utilities (`ubus`, `grep`, `awk`, `socat`, `date`, `sed`) on every 1-second loop quickly saturates a single-core MIPS CPU:

1. Pre-building all 18 binary `"pack"` JSON-RPC LED blobs once into `/tmp/hh40v_led_pkt/` removed repeated `printf` framing work.
2. Tracking `last_lan`, `last_wan`, and `last_sig` skips redundant `ethWanStatus`/`sig` sends on unchanged ticks (`LED_TICKS_10S`: `8` → `5`).
3. Using `read < /proc/uptime`, `/sys/class/net/*`, and phase-splitting heavy `ubus`/`swconfig` checks to every 4th tick (`2s` status, `6s` non-blocking background RF poll) cut process spawning:
   - **Process forks per 10s:** `162` → **`41`** (~75% fewer forks).

---

## 3. Modem & Routing Benchmarks

* **Zero-Reload Route Switching:** Replaced `/etc/init.d/network reload` with direct `ip route replace` + `/etc/hotplug.d/iface/99-hh40v-lte` metric sync (`metric 5` Force-LTE vs `metric 30` fallback). Verified associated Wi-Fi clients stayed connected (`0` disconnects) across `3×` Force-LTE (`13.05 Mbit/s` HTTP download, `33.0 ms` ping) → `4×` reset transitions.
* **`AT+CFUN=4` Standby `--prepare` Stress Test:** `10/10 PASS`, `0` failures, `15–17s` total wake-to-IP time, `0` modem reboots.
