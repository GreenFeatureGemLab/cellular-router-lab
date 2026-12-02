# Front-Panel LED State Machine & WPS Multi-Click Controls

Documentation for [`router-files/usr/bin/hh40v-front-led`](../router-files/usr/bin/hh40v-front-led), [`router-files/usr/bin/hh40v-wps-lte`](../router-files/usr/bin/hh40v-wps-lte), and [`router-files/etc/rc.button/wps`](../router-files/etc/rc.button/wps).

---

## 1. 8-Scenario Front LED Matrix

The daemon synchronizes `blue:wifi` (`QCA9531`) and the `MDM9207` smallboard LEDs on a 1-second phase tick (`phase 0` / `phase 1`).

| Scenario Code | Trigger Condition | Power | Network | Signal Bars (1–3) | Wi-Fi LED | Front LAN |
|---|---|---|---|---|---|---|
| `1_PARASIT` | Travelmate Wi-Fi (`trm_wwan`) up (Prio 1), LTE sleeping | Blinks (Phase 0) | Blue blinks (sync) | Off | Active AP (`phase 0`) | Counter-phase if cable plugged |
| `2_LTE_CONNECTING` | LTE active (`CFUN=1`), waiting for registration / PDP IP | Blinks (Phase 0) | Red blinks (sync) | Off | Active AP (`phase 0`) | Counter-phase if cable plugged |
| `2_LTE_ONLINE` | LTE registered (`CEREG 1/5`) & interface `LTE` up (Prio 2 or Force-LTE) | Blinks (Phase 0) | Blue blinks (sync) | Live CSQ bars (`1..3`) | Active AP (`phase 0`) | Counter-phase if cable plugged |
| `3_WAN_WIFI` | Ethernet WAN (`eth0`) up + Wi-Fi AP on (no LAN switch link) | Off | Solid Blue (Phase 0) | Off | Active AP (`phase 0`) | Blink (`phase 0`) |
| `4_WAN_LAN` | Ethernet WAN (`eth0`) up + LAN switch link (no Wi-Fi AP) | Off | Solid Blue (Phase 0) | Off | Off | Blink (`phase 0`) |
| `5_WAN_LAN_WIFI` | Ethernet WAN (`eth0`) up + Wi-Fi AP + LAN switch link | Off | Solid Blue (Phase 0) | Off | Active AP (`phase 0`) | Blink (`phase 0`) |
| `6_OFFLINE_WIFI` | No uplink, LTE off, Wi-Fi AP on | Off | Off | Off | Active AP (`phase 0`) | Counter-phase if cable |
| `7_OFFLINE_LAN` | No uplink, LTE off, LAN link only | Off | Off | Off | Off | Blink (`phase 0`) |
| `8_OFFLINE_LAN_WIFI` | No uplink, LTE off, Wi-Fi AP + LAN link | Off | Off | Off | Active AP (`phase 0`) | Blink (`phase 0`) |

### Visual Feedback Acknowledgments (`ACK_FILE`)
- **Lock (`LTE` manual off):** Red Network LED briefly pulses.
- **Unlock / Reset:** All 3 Signal bars briefly flash full.

---

## 2. Failover & Priority Rules

1. **Priority 1 — Travelmate (`trm_wwan`):** When upstream Wi-Fi connects (and Force-LTE is off), `hh40v-front-led` puts LTE to sleep via `AT+CFUN=4` (`auto-off`).
2. **Priority 2 — LTE Fallback (`45s` timer):** If both `trm_wwan` and wired `wan` (`eth0`) drop and LTE is not manually locked off (`/etc/hh40v/lte_manual_off`), a **45-second timer** triggers `hh40v-wps-lte auto-on`.
3. **Priority 3 — Ethernet WAN (`eth0`):** Wired WAN connection also puts non-forced LTE to sleep.

---

## 3. WPS Physical Button Mapping (`gpio-528`)

Multi-click collection uses `flock` locking under `/var/lock/hh40v-wps-click.flock`.

| Gesture | Action | Notes |
|---|---|---|
| **`1×` short click** | Standard LTE Toggle (`on` ↔ `off`) | Uses `AT+CFUN=1` / `AT+CFUN=4`; sets `/etc/hh40v/lte_manual_off` when off so auto-failover won't override manual off. |
| **`2×` short clicks** | LED Night Mode Toggle (`leds toggle`) | Bypasses AT lock for instant response; darkens both `QCA9531` and `MDM9207` LEDs. |
| **`3×` short clicks** | Force-LTE Master Override (`/tmp/hh40v_force_lte`) | Brings LTE up with `metric 5` (takes priority over active Travelmate Wi-Fi). |
| **`4×` short clicks** | Reset to Default Policy | Clears Force-LTE & manual-off locks, re-enables LEDs, restores priority mode (`auto-off` if uplink exists, else LTE `on`). |
| **`≥ 3s` long hold** | **Ignored (Backpack Guard)** | Logged as `Rucksack-Klemmschutz` to prevent accidental pocket/bag toggles. |
