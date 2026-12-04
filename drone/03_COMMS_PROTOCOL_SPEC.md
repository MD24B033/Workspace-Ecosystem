# Custom Comms Protocol Spec (Draft v0.1)

Two independent channels, never treated as equally "real-time":

- **Local link (ELRS or your own BLE/WiFi link):** stick control, low latency.
- **Cellular link (multi-SIM):** supervisory commands + telemetry, high latency.

## 1. Packet format (both links, shared structure)

```
| SYNC (2B) | SEQ (4B) | TYPE (1B) | LEN (1B) | PAYLOAD (0-250B) | HMAC (8B) |
```

- `SEQ`: monotonically increasing counter, per session key. Used for replay protection.
- `TYPE`: HEARTBEAT, STICK_CMD, HIGH_LEVEL_CMD (waypoint/RTL/hold), TELEMETRY,
  MODE_CHANGE, CONTROL_HANDOFF, KEY_ROTATE.
- `HMAC`: truncated HMAC-SHA256 over the whole packet using current session key.
  Not optional, even on the "local" link — see loophole #1 below.

## 2. Session setup / pairing
- On first pairing, ground station and drone exchange a shared secret out-of-band
  (e.g. QR code scan, physical button-press pairing window, USB cable at bench) —
  never over the air in the clear.
- Derive a session key from the shared secret + a random nonce per session
  (HKDF). Rotate session key every N minutes or every M packets on the
  cellular link (`KEY_ROTATE` packet, itself authenticated with the outgoing key).

## 3. Multi-SIM failover logic (cellular link)
- Drone carries 2+ SIMs from different carriers in a modem supporting
  dual-SIM or SIM-switching (e.g. via a small relay/mux, or a modem with
  native dual-SIM standby).
- Modem attempts to maintain a lightweight always-on connection (MQTT-over-TLS
  or a raw UDP heartbeat) to your ground server on SIM A; on N consecutive
  missed heartbeats, switch to SIM B, resume heartbeat.
- Ground-station side should also be reachable via a stable public
  endpoint (VPS relay) rather than a dynamic IP, since cellular NAT means
  the drone usually can't be "called" directly — design as drone-initiates-
  connection, server holds the socket open.

## 4. Failsafe / "AI mode" state machine
```
STATE: MANUAL      -- ELRS heartbeat OK -> stay MANUAL
STATE: MANUAL      -- ELRS heartbeat lost -> go to SUPERVISED
STATE: SUPERVISED  -- cellular heartbeat OK -> accept HIGH_LEVEL_CMD only
STATE: SUPERVISED  -- cellular heartbeat lost -> go to AUTONOMOUS_HOLD
STATE: AUTONOMOUS_HOLD -- GPS+baro hold position / RTL per pre-armed setting
STATE: AUTONOMOUS_HOLD -- any heartbeat recovers -> go to SUPERVISED or MANUAL
                          (never resumes MANUAL stick input without an
                           explicit CONTROL_HANDOFF acked by both sides)
```

---

## 5. Loopholes and fixes (this is the part people skip and regret)

### Loophole 1 — "It's just a hobby link, I don't need auth on the local channel"
**Risk:** Anyone with an SDR or a BLE sniffer near you can inject STICK_CMD or
MODE_CHANGE packets and take control, or just deauth/jam and crash it.
**Fix:** HMAC every packet on every link, including local. It costs a few
bytes and a bit of CPU; skipping it is the single most common real-world
drone-hijack vector for homebrew links.

### Loophole 2 — Replay attacks
**Risk:** Attacker records a valid "ARM" or "RTL-cancel" packet and replays it
later.
**Fix:** The `SEQ` field + rejecting any packet with SEQ ≤ last accepted SEQ
for that key. Reject on gap-too-large too (could indicate a restarted/rolled-
back attacker session).

### Loophole 3 — Cellular MITM / carrier-level interception
**Risk:** Cellular traffic can be intercepted at the carrier or via rogue
base stations (IMSI catchers) in theory; your app-layer HMAC prevents command
injection, but doesn't prevent traffic analysis or DoS by a hostile actor near
a cell tower.
**Fix:** Use TLS/DTLS for the transport in addition to your HMAC (belt and
braces — TLS gives you confidentiality, your HMAC/SEQ scheme gives you a
second independent authenticity check even if TLS were somehow misconfigured).

### Loophole 4 — Key stored in flash, extractable via JTAG/SWD
**Risk:** Physical access to the drone (theft, or an "attacker" with a
screwdriver) lets someone dump the session key from flash.
**Fix:** Enable the STM32's readout protection (RDP level 1/2) on production
units. For a hobby project this is optional but worth knowing about — don't
assume "it's just a hobby drone" makes physical extraction irrelevant if
you ever fly it somewhere it could be stolen mid-mission.

### Loophole 5 — GPS spoofing feeding bad position into AUTONOMOUS_HOLD/RTL
**Risk:** A spoofed GPS signal could cause RTL to fly toward a fake "home"
location, or hold position could drift undetected.
**Fix:** Sanity-check GPS against IMU-integrated dead-reckoning and baro
altitude; if GPS position jumps implausibly (speed/acceleration beyond
physical limits), reject the fix and fall back to baro+IMU hold-in-place
rather than trusting a single sensor blindly. This is standard practice in
ArduPilot/PX4 — another reason to build on their sensor-fusion code rather
than trusting one raw GPS feed yourself.

### Loophole 6 — Silent control handoff
**Risk:** If control silently switches from cellular back to manual ELRS the
instant it's detected, an attacker who's jamming ELRS intermittently could
cause flapping/unstable handoffs, or a legitimate operator could be surprised
by sudden stick authority they didn't expect.
**Fix:** `CONTROL_HANDOFF` requires an explicit ack from the ground station
side before the drone actually cedes authority back to a "lower-latency but
just-recovered" link. Also enforce a minimum stable-link duration (e.g. 2
seconds of clean heartbeats) before promoting a link, to avoid flapping.

### Loophole 7 — Multi-SIM failover as a DoS vector
**Risk:** If your failover logic switches SIMs too eagerly, an attacker
running a cheap jammer on one carrier's band could force constant
switching and burn time/battery on modem re-registration instead of flying.
**Fix:** Require sustained loss (not a single missed heartbeat) before
switching SIMs, and cap switch frequency (e.g. no more than 1 switch per
30s) — fall through to AUTONOMOUS_HOLD if switching isn't stabilizing things.

### Loophole 8 — No geofence
**Risk:** A bug in your own waypoint/RTL code (not even an attacker) sends
the drone somewhere unintended — this is the most common real cause of "lost
drone" incidents, more than hacking.
**Fix:** Hard geofence enforced in FC firmware (independent of the comms
stack) — refuse to arm or immediately RTL if predicted position would exceed
a configured radius/altitude, regardless of what command it received.

---

## Practical recommendation
Implement loopholes 1, 2, 6, and 8 (HMAC+SEQ, explicit handoff ack, hard
geofence) before your first outdoor flight with the custom protocol — these
are the ones most likely to cause an actual crash or loss, not just a
theoretical security issue. Loopholes 3-5 and 7 matter more once you're
flying BVLOS/autonomous regularly.
