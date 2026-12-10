# Implementation notes

This file is for the people (and the Claude sessions) who write the firmware. People who just want to build and use the tree should read the [README](README.md) instead.

It describes the final application first, then the steps to get there, then the tools and the release procedure, then the open items. When a decision changes, update this file in the same commit as the code.

## Contents

1. [Ground rules](#1-ground-rules)
2. [Final application: `03app_razzle_dazzle_led_bedazzle`](#2-final-application-03app_razzle_dazzle_led_bedazzle)
   1. [Architecture](#21-architecture)
   2. [Execution model and timing](#22-execution-model-and-timing)
   3. [UWB ping-pong](#23-uwb-ping-pong)
   4. [CIR readout](#24-cir-readout)
   5. [Motion detection](#25-motion-detection)
   6. [Animation engine](#26-animation-engine)
   7. [LED driver: PWM + EasyDMA](#27-led-driver-pwm--easydma)
   8. [Debug output](#28-debug-output)
   9. [Configuration constants](#29-configuration-constants)
3. [Steps to get there](#3-steps-to-get-there)
4. [Tools and releases](#4-tools-and-releases)
5. [Open items](#5-open-items)

## 1. Ground rules

- **Target.** Qorvo DWM3001CDK: Nordic nRF52833 (Cortex-M4F at 64 MHz, 512 KB flash, 128 KB RAM, hardware FPU) plus a Qorvo DW3110 UWB radio on SPI.
- **Bare metal.** C with direct register access. No Nordic SDK, no Zephyr, no WLED, no Qorvo application framework. The only third-party code we reuse is the Waldo DW3000 driver.
- **Toolchain.** Segger Embedded Studio (SES), one `.emProject` per project, flashed and debugged over the on-board J-Link.
- **Repo layout.** We follow the Waldo / aiotsystems microbit conventions:
  ```
  common/
    bsp/          nRF52833 peripherals: board.h (pin map), gpio, spim, uart, timer, neopixel ...
    drv/          chip drivers: dw3000 (reused from Waldo)
  projects/
    00std_neopixel/
    01bsp_neopixel/
    02drv_uwb_pingpong_cir/
    03app_razzle_dazzle_led_bedazzle/
  tools/          host-side Python (GIF renderer, motion-level plotter)
  ```
  Projects are numbered by category: `00std_` is a standalone single file, `01bsp_` uses `common/bsp`, `02drv_` adds `common/drv`, `03app_` is a full application.
- **Floating point is fine.** The FPU makes single-precision `float` cheap. Avoid `double`: it's done in software.
- **One image for both nodes, no roles.** Both boards run the same hex file, and nothing in it identifies a particular board: no device-ID table, no build-time role. The radio protocol is symmetric (see [§2.3](#23-uwb-ping-pong)).

## 2. Final application: `03app_razzle_dazzle_led_bedazzle`

### 2.1 Architecture

Each node runs the same code and does three things: exchange UWB frames with the other node, turn every received frame's CIR into a motion level, and animate its own 50-LED string from that motion level.

```
             DW3110 IRQ                          TIMER tick (50 Hz)
                 │                                      │
                 ▼                                      ▼
 ┌──────────────────────────────┐     ┌──────────────────────────────────┐
 │ pingpong                     │     │ anim                             │
 │  RX ok → cir_read()          │     │  anim_step(level, dt)            │
 │        → motion_update()  ───┼──►  │   → pixels[50][3] (linear RGB)   │
 │        → TX reply after 10ms │level│  apply cap + gamma               │
 │  silence (random 15–25 ms)   │     │  neopixel_show() → PWM + EasyDMA │
 │        → TX on its own       │     └──────────────────────────────────┘
 └──────────────────────────────┘
```

Modules of the application (each a `.c`/`.h` pair in `projects/03app_razzle_dazzle_led_bedazzle/`, unless it is generic enough to move to `common/`):

| Module | Role |
|---|---|
| `main.c` | Init, main loop, event dispatch |
| `pingpong.{c,h}` | Symmetric UWB frame exchange state machine |
| `cir.{c,h}` | Reads the CIR window from the DW3110 accumulator |
| `motion.{c,h}` | CIR → motion level in [0, 1]: normalization, baseline, energy, smoothing |
| `anim.{c,h}` | Animation state machine, sparkles, colors |
| `common/bsp/neopixel.{c,h}` | WS2812B driver on PWM0 + EasyDMA |
| `common/drv/dw3000` | Radio driver, reused from Waldo |

### 2.2 Execution model and timing

- **No RTOS.** A main loop sleeps with `__WFE()` and processes flags set by interrupt handlers. Interrupt handlers only set flags and copy small amounts of data; all processing happens in the main loop.
- **Events:**
  - `EVT_UWB`: DW3110 IRQ line (GPIOTE). The main loop reads the status register and handles RX good, RX error, RX timeout, TX done.
  - `EVT_TICK`: a TIMER (or RTC) interrupt at 50 Hz, the animation frame rate.
  - `EVT_REPLY`: a one-shot TIMER compare, `T_REPLY` after a good RX: time to transmit the reply.
- **CPU budget per 20 ms frame** (estimates, to be measured in step 4):

  | Task | Time |
  |---|---|
  | CIR read over SPI: 64 taps × 6 bytes = 384 bytes, plus overhead | ≈ 0.5 ms at 8 MHz SPI |
  | Motion computation: 64 complex taps, float | < 0.1 ms |
  | Animation step + gamma for 150 bytes | < 0.2 ms |
  | Expand 150 bytes to 1,200 PWM words | < 0.2 ms |
  | PWM transfer (EasyDMA, CPU free) | 1.5 ms |

  The load is a few percent of the CPU, so no task needs to preempt another.
- **Order of operations on a tick:** first finish the previous `neopixel_show()` if it's still running (it won't be: 1.5 ms ≪ 20 ms), then `anim_step()`, then `neopixel_show()`. The 18 ms gap between transfers far exceeds the 300 µs latch time, so no explicit latch wait is needed in the app.
- **Interrupt priorities:** DW3110 IRQ above the tick, so a frame is never left sitting in the radio while the animation computes. Neither handler does real work, so this matters little.

### 2.3 UWB ping-pong

We don't range; we only need a steady stream of received frames on each node so each can read a fresh CIR. Timestamps and delayed TX are not required.

**Symmetric protocol: no roles.** Both nodes run the same state machine, with two rules:

1. **Reply.** After a good RX, read the CIR, then transmit a frame `T_REPLY` (10 ms) after the received frame.
2. **Break the silence.** After each TX, and at boot, turn the receiver on with a timeout drawn at random between `T_SILENCE_MIN` and `T_SILENCE_MAX` (15–25 ms). If the timeout expires with no good RX, transmit anyway.

In steady state the frames alternate every 10 ms, so each node receives one frame, and reads one CIR, every 20 ms. Rule 2 starts the exchange at boot: whichever node times out first transmits, and the other replies. It also restarts the exchange after a lost frame or when a board reboots. If both nodes time out and transmit at the same moment, both frames are lost; the next timeouts are drawn independently, so the collision doesn't repeat.

Constraints on the timings: `T_SILENCE_MIN` must be well above `T_REPLY` plus the frame duration (≈ 1–2 ms), so a node waiting for a reply never transmits on top of it. The random draw uses the nRF RNG peripheral, so the two boards' sequences are independent from power-up.

**Frame format.** Payload after the PHY header, FCS added by the radio:

| Byte | Field | Value |
|---|---|---|
| 0 | `type` | `0x01` = data frame (anything else is ignored) |
| 1 | `seq` | Received `seq` + 1 for a reply; random for a frame sent after silence |
| 2 | `level` | Sender's current motion level × 255. Informational only: each node animates from its own level (see [§5](#5-open-items)) |
| 3–6 | `src` | Low 32 bits of the sender's FICR device ID. Used only to ignore our own reflections and for logging, never to pick a behavior |
| 7–8 | FCS | CRC-16, added and checked by the DW3110 |

**Error handling.**
- RX timeout, PHY or CRC error, or a frame with an unknown `type` or our own `src`: no motion update; rule 2 applies.
- Each node counts timeouts. After 50 in a row (about 1 s), it logs a warning and re-initializes its receiver, then carries on.
- Neither node ever stops animating because of the radio.
- This protocol assumes exactly two nodes. With a third node (open item 10), rule 1 would make every node reply to every frame; that design will need a different scheme, such as one node transmitting and the others only listening.

**Radio configuration.** Start from the Waldo configuration (channel, preamble length, PRF, data rate, SFD). Since we use the CIR rather than timestamps:
- Use the Ipatov preamble CIR. No STS is needed.
- A longer preamble accumulates more symbols and gives a cleaner CIR, so prefer 1024 symbols if the 20 ms period allows. It does easily: a frame with a 1024-symbol preamble lasts about 1–2 ms.
- Enable the CIA diagnostics so the first-path index and quality registers are filled in. In the Qorvo API this is `dwt_configciadiag()`; check how Waldo does it.

### 2.4 CIR readout

After each good RX, `cir_read()` fills a window of `CIR_N` complex taps starting a little before the first path.

1. **First-path index.** Read it from the IP diagnostics (Ipatov first-path index register). The value is fixed point with fractional bits: keep both the integer part `fp_int` and the fraction `fp_frac`. *Verify the register and format against the DW3000 user manual and the Waldo driver.*
2. **Window.** `start = fp_int − CIR_PRE`, read taps `start … start + CIR_N − 1`. Defaults: `CIR_PRE = 4`, `CIR_N = 64`.
3. **Accumulator read.** Read `CIR_N` taps from the accumulator memory. Each tap is 6 bytes: 3 bytes real, 3 bytes imaginary, each a signed 18-bit value stored in 24 bits (sign-extend from bit 17). The read returns one dummy byte first, which must be discarded. The accumulator clock must be enabled before the read. *Verify all three points (tap format, dummy byte, clock enable) against the user manual and Waldo's `readaccdata` equivalent.*
4. **Output.** `float complex h[CIR_N]` (or separate `re[]`/`im[]` arrays), plus `fp_frac`.

Read the CIR before transmitting the reply, so a TX can't disturb the accumulator. At 0.5 ms, the read fits easily in `T_REPLY`.

### 2.5 Motion detection

`motion_update(h, fp_frac)` runs once per received frame and updates the motion level. "Something is moving near the tree" is all we need; this is not gesture recognition.

1. **Phase normalization.** The two radios have independent clocks, so the absolute phase of the CIR changes from frame to frame. Rotate the whole window by the conjugate of the first-path tap's phase:
   `h_k ← h_k · conj(h_fp) / |h_fp|`, where `fp = CIR_PRE`.
   Every tap's phase is now relative to the direct path.
2. **Amplitude normalization.** Divide the window by `sqrt(Σ |h_k|²)`, so changes in receiver gain or in the direct path's strength don't look like motion.
3. **Baseline.** Per-tap exponential moving average of the normalized CIR:
   `b_k ← (1 − α) · b_k + α · h_k`, with `α = ALPHA_BASELINE` (0.01 per frame, about 2 s time constant at 50 frames/s; tune towards 0.001 for tens of seconds).
   - Initialize with the first good frame.
   - **Freeze the update while the motion level is above `LEVEL_FREEZE`**, so people standing near the tree aren't learned into the baseline too quickly.
   - Also update slowly when the level stays high for very long (e.g. after 5 min, use `α / 10`), so a moved piece of furniture doesn't keep the tree excited forever.
4. **Motion energy.** Only the taps after the first path carry reflections from the room:
   `m = Σ_{k = CIR_PRE + CIR_GUARD … CIR_N − 1} |h_k − b_k|²`
   with `CIR_GUARD = 2` taps to skip the direct path's own main lobe. `m` is already relative to the window energy because of step 2.
5. **Smoothing.** Fast attack, slow release:
   - if `m > m_s`: `m_s ← m_s + A_ATTACK · (m − m_s)`, with `A_ATTACK = 0.5`
   - else: `m_s ← m_s + A_RELEASE · (m − m_s)`, with `A_RELEASE` chosen for a 1–2 s decay (≈ 0.02 at 50 frames/s).
6. **Mapping.** `level = clamp((m_s − M_THRESHOLD) · M_GAIN, 0, 1)`. `M_THRESHOLD` sits just above the empty-hall noise floor; `M_GAIN` makes a person walking at about 1–2 m from the tree reach a level near 1. Both are tuned on site from the step-3 logs.

**Known risk: sub-tap misalignment.** The first-path index has a fractional part. If the integer part jitters between frames, the window shifts by one tap and `m` jumps even in an empty hall. Mitigations, in order:
1. Keep `fp_int` fixed while it varies by less than one tap (hysteresis), and re-align only on a real change.
2. Compare magnitudes only: `m = Σ (|h_k| − |b_k|)²`. This drops phase information and is robust to phase noise and small shifts, at some loss of sensitivity.

Step 3 must log raw windows so we can choose with data.

### 2.6 Animation engine

`anim_step(level, dt)` runs at 50 Hz and writes linear RGB into `pixels[50][3]`. LED 0 is at the bottom of the tree, and "up" means increasing index. The reference behavior is the GIF renderer [`razzle_dazzle_led_bedazzle.gif.py`](razzle_dazzle_led_bedazzle.gif.py); the firmware should look like it.

**Two envelopes.** A single motion level can't produce both "sparkles stop within 1–2 s" and "back to amber after about 60 s". So the animation tracks two values:
- `level`: the fast motion level from [§2.5](#25-motion-detection). It drives the sparkles.
- `excite`: rises with `level` (`excite = max(excite, level)`), holds for `T_HOLD` (60 s) after `level` drops below `LEVEL_ACTIVE`, then eases to 0 over `T_EASE` (5 s). It drives the base color and brightness.

**States** (derived from `excite`, used for logging and readability):

| State | Condition | Behavior |
|---|---|---|
| `IDLE` | `excite == 0` | Amber breathing, optional red twinkles |
| `ACTIVE` | `level ≥ LEVEL_ACTIVE` | Base color towards gold and white, sparkles |
| `CALMDOWN` | `excite > 0`, `level < LEVEL_ACTIVE` | No new sparkles; existing ones finish; base color returns to amber when the hold expires |

**Base layer.** For every LED:
- `breath = 0.5 + 0.5 · sin(2π · t / T_BREATH − π/2)`, with `T_BREATH = 5 s`
- `base = lerp(AMBER, GOLD, min(1.3 · excite, 1))`
- `brightness = 0.30 + 0.45 · breath · (1 − excite) + 0.55 · excite`
- `color = base · brightness`

So the breathing fades out as the tree gets excited, and the tree is at its steadiest and brightest when people are around.

**Sparkles.** A fixed pool of `SPARK_MAX` (16) sparkles, each with a float position, a color (gold, or white with probability 0.35) and an active flag.
- Spawn: each frame, with probability `SPARK_RATE · level` (0.9 · level), start a free sparkle at position 0.
- Move: `pos += SPARK_V0 + SPARK_V1 · level` LEDs per frame (0.6 + 2.6 · level).
- Draw: a head at `pos` and a tail of `SPARK_TAIL` (5) LEDs fading linearly. Combine with the base layer by per-channel `max`.
- Retire when `pos > NPS + SPARK_TAIL`.
- **Calm-down fade from the top:** when in `CALMDOWN`, sparkles above index `top = NPS · (1 − fade)` dim to 0, where `fade` rises from 0 to 1 over `T_EASE`. This gives the "fading out from the top down" effect.

**Optional red twinkles (idle only).** Up to 3 LEDs at a time slowly ramp to dim red and back (2–3 s each), at random positions. Disabled by default (`TWINKLE_RED = 0`) until we've seen it on the tree.

**Colors** (linear RGB, before cap and gamma; the same values as the GIF renderer):

| Name | R, G, B |
|---|---|
| `AMBER` | 255, 130, 25 |
| `GOLD` | 255, 205, 70 |
| `WHITE` | 255, 245, 220 |

**Output stage**, per channel, in this order:
1. `v = round(clamp(color, 0, 255))`
2. Gamma: `v = GAMMA[v]`, a `const uint8_t[256]` table for γ = 2.2, generated once by a script and committed.
3. Brightness cap: `v = (v · BRIGHTNESS_MAX) >> 8` with `BRIGHTNESS_MAX = 128` (50%). The cap is applied after gamma so it really limits the PWM duty and therefore the current: worst case 50 × 60 mA × 0.5 = 1.5 A per string.
4. Store in GRB order for the driver.

Randomness: a small xorshift32 PRNG, seeded from the nRF RNG peripheral at boot, so the two nodes don't sparkle in lockstep.

### 2.7 LED driver: PWM + EasyDMA

`common/bsp/neopixel.{c,h}`:

```c
void neopixel_init(uint8_t pin, uint16_t n);     // n ≤ NEOPIXEL_MAX (50)
void neopixel_set(uint16_t i, uint8_t r, uint8_t g, uint8_t b);
void neopixel_show(void);                        // non-blocking, returns once the DMA is started
bool neopixel_busy(void);
```

The driver takes the final values: gamma and brightness cap are the application's job.

**WS2812B timing to produce:**

| Parameter | Value |
|---|---|
| Bit period | 1.25 µs (800 kHz) |
| 0 bit | high 0.40 µs, low 0.85 µs |
| 1 bit | high 0.80 µs, low 0.45 µs |
| Tolerance | about ±150 ns |
| Bit order | 24 bits per LED, G then R then B, MSB first |
| Latch | line low ≥ 300 µs (≥ 280 µs on recent WS2812B parts) |

UART can't be used: it idles high, adds start and stop bits, and the nRF can't invert TX.

**PWM0 configuration:**
- `PRESCALER = DIV_1` (16 MHz, 62.5 ns per tick), `MODE = Up`, `COUNTERTOP = 20` → 1.25 µs per bit.
- `DECODER`: `LOAD = Common`, `MODE = RefreshCount`. `SEQ[0].REFRESH = 0`, `SEQ[0].ENDDELAY = 0`. `LOOP = 0`.
- `PSEL.OUT[0] = pin`; the other channels disconnected. Configure the GPIO as an output driven low **before** enabling the PWM, so the pin idles low when the PWM is stopped.
- One `uint16_t` per bit:
  - 0 bit: `6 | 0x8000` → 6 × 62.5 = 375 ns high
  - 1 bit: `13 | 0x8000` → 13 × 62.5 = 812.5 ns high
  - Bit 15 is the polarity bit. These values follow Adafruit's nRF52 NeoPixel driver. **Check on the scope that each bit starts high**; flip bit 15 in both constants if the waveform is inverted.
- Buffer: `static uint16_t seq[NEOPIXEL_MAX * 24 + 2]` in RAM (EasyDMA can't read flash). The 2 trailing words are `0 | 0x8000` (duty 0) so the line ends low. Confirm on the scope.
- `neopixel_show()`: expand `pixels` into `seq`, set `SEQ[0].PTR`/`SEQ[0].CNT`, enable the short `SEQEND0 → STOP`, trigger `TASKS_SEQSTART[0]`.
- `neopixel_busy()`: true until `EVENTS_STOPPED`. The driver itself must refuse to start a new transfer less than 300 µs after the previous one stopped (check with a timer or a busy-wait), so that callers other than the 50 Hz app are safe too.

**Fallback, if PWM gives trouble:** SPIM at 4 MHz, 5 SPI bits per LED bit: `11000` for 0, `11100` for 1. MOSI must idle low and there must be no gaps between bytes longer than a few µs; check both on the scope.

### 2.8 Debug output

UART over the J-Link virtual COM port (nRF52833 TXD = P0.15, RXD = P0.19, per the DWM3001CDK Quick Start Guide), 115200 baud, 8N1. These two pins also appear on J10 (pins 8 and 10) but are reserved for this UART: never use them for anything else.

One ASCII line per event, comma-separated so it can be logged and plotted directly:

| Line | When | Fields |
|---|---|---|
| `B,<deviceid>,<version>` | Boot | FICR device ID, firmware version |
| `M,<ms>,<seq>,<fp>,<m>,<m_s>,<level>,<excite>` | Each processed frame | Time, sequence number, first-path index, raw and smoothed motion energy, level, excite |
| `E,<ms>,<code>` | Radio error or timeout | Error code |
| `S,<ms>,<rx_ok>,<rx_err>,<timeouts>` | Every 10 s | Counters |

A compile-time `DEBUG_CIR` flag also dumps the raw window (`C,<seq>,<re0>,<im0>,…`) for offline analysis. It adds about 1 KB per frame, so it's for step 3 only and needs a higher baud rate (1 Mbaud).

A host script, `tools/plot_motion.py`, reads the serial port and plots `m`, `m_s` and `level` live, and can save the session to CSV.

### 2.9 Configuration constants

All tunables live in one header, `projects/03app_razzle_dazzle_led_bedazzle/config.h`, so on-site tuning touches a single file.

| Constant | Default | Meaning |
|---|---|---|
| `FW_VERSION` | `"0.1.0"` | Printed at boot; bumped for each release ([§4.3](#43-releases)) |
| `LED_DATA_PIN` | P0.23 (J10 pin 5) | In `common/bsp/board.h` |
| `NPS` | 50 | LEDs per string |
| `FPS` | 50 | Animation frame rate |
| `T_REPLY` | 10 ms | Delay from a received frame to our reply |
| `T_SILENCE_MIN`, `T_SILENCE_MAX` | 15 ms, 25 ms | Random RX timeout after which a node transmits on its own |
| `CIR_N`, `CIR_PRE`, `CIR_GUARD` | 64, 4, 2 | CIR window |
| `ALPHA_BASELINE` | 0.01 | Baseline EMA weight per frame |
| `LEVEL_FREEZE` | 0.2 | No baseline update above this level |
| `A_ATTACK`, `A_RELEASE` | 0.5, 0.02 | Smoothing |
| `M_THRESHOLD`, `M_GAIN` | from step 3 | Mapping to level |
| `LEVEL_ACTIVE` | 0.1 | Level counted as "motion" for the hold timer |
| `T_HOLD`, `T_EASE` | 60 s, 5 s | Calm-down timing |
| `T_BREATH` | 5 s | Breathing period |
| `SPARK_MAX`, `SPARK_RATE`, `SPARK_V0`, `SPARK_V1`, `SPARK_TAIL` | 16, 0.9, 0.6, 2.6, 5 | Sparkles |
| `TWINKLE_RED` | 0 | Optional red twinkles in idle |
| `BRIGHTNESS_MAX` | 128 | Global cap, /256 |

## 3. Steps to get there

Each step is a project of its own, kept in the repo after it's done: they're the test benches for when something breaks later. Don't start a step before the previous one passes its checks.

### Step 0: repo skeleton

- **Do:** create `common/`, `projects/`, `tools/`; bring in the Waldo `common/bsp` and `common/drv/dw3000` (how: see [§5](#5-open-items)); move the GIF script to `tools/`; set `LED_DATA_PIN` to P0.23 in `board.h`.
- **Done when:** a Waldo example project builds unchanged from this repo's `common/`.

### Step 1: `00std_neopixel`

- **Do:** a single `main.c` with no dependencies. Drive PWM0 + EasyDMA as in [§2.7](#27-led-driver-pwm--easydma), with the constants hard-coded. Patterns, cycling every 2 s: all red, all green, all blue, all white (all at 10% brightness), then a single dot moving up the string at 50 fps.
- **Check on the scope or logic analyzer:**
  - bit period 1.25 µs; T0H ≈ 375 ns; T1H ≈ 812 ns
  - each bit starts with a rising edge (else flip bit 15)
  - the line idles low between frames and after reset, and the latch gap is ≥ 300 µs
  - the first 24 bits on the wire match the G, R, B bytes of LED 0
- **Check on the string:** colors are right (not swapped G/R), all 50 LEDs work, the dot goes up from the bottom, no flicker, and the string is dark while the board is held in reset.
- **Done when:** all of the above pass, and a scope screenshot of one bit of each type is saved in the project folder.

### Step 2: `01bsp_neopixel`

- **Do:** move the driver to `common/bsp/neopixel.{c,h}` with the API of [§2.7](#27-led-driver-pwm--easydma), including the non-blocking `neopixel_show()` and the 300 µs guard. Rewrite the step-1 patterns on top of it. Add the gamma table and the brightness cap in the test app (they'll move to `anim.c` in step 4), and a smooth fade to check that gamma looks right.
- **Done when:** the step-1 checks pass again, and the fade looks even to the eye from dark to full.

### Step 3: `02drv_uwb_pingpong_cir`

- **Do:** ping-pong between two boards as in [§2.3](#23-uwb-ping-pong), CIR readout as in [§2.4](#24-cir-readout), motion computation as in [§2.5](#25-motion-detection), UART output as in [§2.8](#28-debug-output) including `DEBUG_CIR`. No LEDs. Write `tools/plot_motion.py`.
- **Check:**
  - Ping-pong runs for 10 minutes with ≥ 99% good frames in both directions, at 1–3 m apart.
  - The exchange starts within 100 ms whichever board powers up first, and resumes within 100 ms after either board is reset.
  - The first-path index is stable (± 1 tap) when nothing moves.
  - Recordings, in the real entrance hall with the boards in their final positions: 5 min empty, then people walking past at 1, 2 and 4 m, then someone standing still next to the tree for 2 min.
  - From the recordings, choose phase-based or magnitude-only energy, then set `M_THRESHOLD`, `M_GAIN` and `ALPHA_BASELINE`.
- **Done when:** in the recordings, `level` stays at 0 in the empty hall (no false trigger longer than one frame), reaches ≥ 0.5 within 300 ms of someone walking past at 2 m, and decays to 0 within 2 s after they've gone.

### Step 4: `03app_razzle_dazzle_led_bedazzle`

- **Do:** integrate everything as in [§2](#2-final-application-03app_razzle_dazzle_led_bedazzle): the symmetric protocol, the animation engine, the two envelopes, `config.h`. Measure the CPU budget of [§2.2](#22-execution-model-and-timing) by toggling a spare GPIO around each task.
- **Check:**
  - Side by side with the GIF renderer, the idle, active and calm-down behaviors look the same.
  - Unplugging one node: the other keeps breathing in amber and recovers within 1 s when the first comes back.
  - Powering up in any order: no flash of random colors.
  - Current at full excitement ≤ 1.6 A per string (measure at the supply).
  - Soak test: 24 h on the tree with no lock-up, logging `S` lines.
- **Done when:** all checks pass and the tree is in the hall.

## 4. Tools and releases

### 4.1 Projects

| Project | What it does |
|---|---|
| `00std_neopixel` | Standalone single-file test: drives 50 LEDs with a static pattern, then a moving dot. Validates the pin and timing on the scope. |
| `01bsp_neopixel` | Same, using the reusable `common/bsp/neopixel.{c,h}` driver: `neopixel_init(pin, n)`, `neopixel_set(i, r, g, b)`, `neopixel_show()`. |
| `02drv_uwb_pingpong_cir` | Two-node UWB ping-pong with CIR readout and motion-level computation. Streams the motion level over UART for tuning. |
| `03app_razzle_dazzle_led_bedazzle` | The full application: ping-pong, motion detection and the animations, at 50 fps. One image for both boards. |

In short:
- **LEDs.** The PWM peripheral with EasyDMA generates the WS2812B bit stream (800 kHz) from a buffer in RAM, so the CPU stays free for the radio and the math.
- **Motion.** After each received UWB frame, a node reads the channel impulse response (CIR), compares it with a slowly updated "empty hall" baseline, and turns the difference into a motion level between 0 and 1.
- **Animation.** The motion level drives the animation described in the README.

### 4.2 Regenerating the animation GIF

The GIF in the README is rendered by a Python script, the reference for how the animation should look ([§2.6](#26-animation-engine)). It needs Python 3 with Pillow and NumPy:

```
pip install pillow numpy
python razzle_dazzle_led_bedazzle.gif.py
```

This writes `razzle_dazzle_led_bedazzle.gif` next to the script. To write it elsewhere, pass a path: `python razzle_dazzle_led_bedazzle.gif.py out.gif`. It runs on Windows, Linux and macOS. In step 0, the script moves to `tools/`; update the README image link and these commands at the same time.

### 4.3 Releases

The README tells users to download the hex file from the repository's GitHub Releases page and flash it onto both boards with SEGGER tools. To make a release:

1. Bump `FW_VERSION` in `config.h` (it's printed in the UART boot line, [§2.8](#28-debug-output)), commit, and tag the commit `vMAJOR.MINOR.PATCH`.
2. In SES, build `03app_razzle_dazzle_led_bedazzle` in the `Release` configuration from a clean checkout of the tag.
3. Rename the output hex file to `razzle_dazzle_led_bedazzle.hex`. It must be a complete image: it is flashed after a full chip erase, so it can't rely on anything else being in flash.
4. Flash it onto a pair of boards with exactly the steps in the README, and check that the boards boot, show the version on the UART, and exchange frames.
5. Create the GitHub release from the tag, attach the hex file, and list the changes in the release notes.

## 5. Open items

| # | Item | Notes | Needed by |
|---|---|---|---|
| 1 | **`LED_DATA` GPIO** | **Decided:** P0.23, J10 pin 5 (`SCL_RPI` in the Qorvo DWM3001CDK Quick Start Guide, Table 3). With 5 V on pin 4 and GND on pin 6, a single 2 × 2 header on J10 pins 3–6 does everything. Pin 3 (P0.26) is the spare if P0.23 turns out to be busy. Still to check in step 0: Waldo's `board.h`, and the DWM3001C module datasheet, don't use P0.23 (for example for the module's accelerometer I2C bus); and in step 1, nothing on the board loads the line (look for pull-ups on the scope). Rejected: P0.15 and P0.19 (J10 pins 8 and 10), the UART to the J-Link. | Step 0 |
| 2 | **How to bring in Waldo's `common/`** | Copy (simple, but drifts), git submodule (stays in sync, more friction), or vendored with a note of the source commit. | Step 0 |
| 3 | **Waldo radio configuration** | Channel (5 or 9), preamble length, PRF, data rate. Check that a 1024-symbol preamble is supported in Waldo's driver config. | Step 3 |
| 4 | **DW3000 register details** | First-path index register and format, accumulator tap format, dummy byte, accumulator clock enable ([§2.4](#24-cir-readout)). Confirm against the user manual and Waldo. | Step 3 |
| 5 | **PWM polarity bit** | Confirm on the scope that `0x8000` gives a rising edge first, and that the trailing words leave the line low. | Step 1 |
| 6 | **Phase or magnitude** | Choose from step-3 recordings ([§2.5](#25-motion-detection)). | Step 3 |
| 7 | **Tuning** | `T_REPLY`, `CIR_N`, `ALPHA_BASELINE`, `M_THRESHOLD`, `M_GAIN`: all from on-site recordings. | Step 3 |
| 8 | **Two-envelope calm-down** | The 60 s hold is our reading of the brief. Confirm it looks right on the tree, or simplify to a single level with a 60 s release. | Step 4 |
| 9 | **Share motion level between nodes** | Each node currently animates from its own level only ("side awareness"). If one side is much less sensitive, the `level` byte in the frame lets each node use `max(own, 0.5 · other)`. Decide after step 4. | After step 4 |
| 10 | **Third board** | A third DWM3001CDK in the tree as an extra transmitter, with both string nodes listening, gives each node two links to the room instead of one. Baseline is two nodes. Decide after step 3 based on sensitivity. | After step 3 |
| 11 | **Red twinkles in idle** | Off by default; try on the tree. | Step 4 |
| 12 | **Board placement** | Where the two boards sit under the tree determines which part of the hall each "sees". Try a few positions during step 3. | Step 3 |
| 13 | **Board power in the hall** | **Decided:** each board is powered from its LED supply through J10 pin 4 (VRPI; pin 2 is the same net). The board diode-ORs VRPI with both USB inputs (D16, D14, D6, then the MAX40203 ideal diode U2), so USB can stay plugged in. Still to confirm: nothing in the firmware depends on the J-Link being enumerated, since in the hall there's no computer. | Step 4 |
| 14 | **Flashing procedure** | Check the README flashing steps on a factory-fresh DWM3001CDK: whether the Qorvo demo firmware leaves the nRF52833's access port protection (APPROTECT) on, so J-Link asks to unlock and erase; and whether the J-Link OB also offers drag-and-drop flashing (a `JLINK` USB drive), which would be simpler for users. | First release |
