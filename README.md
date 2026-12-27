<div align="center">

# No Risk, Full Push

**Setup helper, live telemetry map, and AI race engineer for EA Sports F1 25 & F1 26.**

[![Release](https://img.shields.io/github/v/release/zelario/no-risk-full-push?style=flat-square&color=c81e1e&label=release)](https://github.com/zelario/no-risk-full-push/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-1f2328?style=flat-square&logo=windows)](https://github.com/zelario/no-risk-full-push/releases/latest)
[![Games](https://img.shields.io/badge/games-F1%2025%20%26%20F1%2026-1f2328?style=flat-square)](https://github.com/zelario/no-risk-full-push/releases/latest)
[![License](https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square)](LICENSE)

[Download](https://github.com/zelario/no-risk-full-push/releases/latest) · [Features](#features) · [Quick Start](#quick-start) · [In-Game Setup](#in-game-telemetry-setup) · [Voice Radio](#voice-radio) · [Example](#real-world-example-nurburgring-ab-test)

<br />

<img src="docs/preview.jpg" alt="No Risk, Full Push showing live corner balance telemetry, setup sheet, and AI race engineer at Algarve International Circuit" width="100%" />

</div>

## Features

- **535 real setups:** Time Trial baselines from fast laps on F1Laps for both F1 25 and F1 26, with direct links to each original setup.
- **Live balance map:** Paints every corner entry and exit as you drive so you can see where the car understeers, oversteers, locks up, or spins the rear tyres.
- **Lap replay & worst turns:** Highlights your three worst corners, compares your last lap against your session average, and lets you replay any completed lap.
- **AI race engineer:** Tell it what the car is doing (for example, *"understeer on entry in turn 7"*) and it checks your telemetry, separates driving errors from setup issues, and suggests concrete slider changes.
- **Hands-free voice radio:** Talk to your engineer while driving fullscreen using a keyboard key or controller button, and hear the answer back in your headset.
- **Mod tracks & setup adaptation:** Builds a starting setup for mod tracks (like Portimão, Sepang, or Mugello) by matching them to official circuits, and adapts any dry Time Trial setup for **Race** or **Wet** conditions on demand.
- **Live setup sync & presets:** Mirrors your in-game car setup automatically and lets you save and reload your own presets under **My setups**.
- **Live Race Hub (F1 25 & F1 26):** Switches automatically during Race and Sprint sessions to show live pace-loss and tyre-wear corner maps, F1 26 super-clipping & live-vs-average battery curves, F1 25 multi-lap reserve trends, rain forecast, SC/VSC/Red Flag protection, and a dedicated parc-fermé AI race engineer.
- **Team-matched accent colours:** Automatically adapts the UI accent colour to your in-game car livery or any team theme in Settings.

## Quick Start

### Option 1: Standalone Windows `.exe` (no Python required)

1. Download and extract `NoRiskFullPush-v1.1.1-win64.zip` from [GitHub Releases](https://github.com/zelario/no-risk-full-push/releases/latest).
2. *(Optional)* To use the AI Race Engineer and Voice Radio, get a free [Gemini API key](https://aistudio.google.com/apikey), copy `.env.example` to `.env` next to `NoRiskFullPush.exe`, and add your key:
   ```env
   GEMINI_API_KEY=your_api_key_here
   ```
3. Open `NoRiskFullPush.exe`.

### Option 2: Run with Python

Requires Windows 10/11, Python 3.13+, and [Node.js](https://nodejs.org/) (used once to build the frontend automatically).

1. Clone the repository and install the required Python packages:
   ```bash
   git clone https://github.com/zelario/no-risk-full-push.git
   cd no-risk-full-push
   pip install -r requirements.txt
   ```
2. *(Optional)* Copy `.env.example` to `.env` in the project root and add your `GEMINI_API_KEY`.
3. Launch the app:
   ```bash
   python desktop.pyw
   ```

> [!NOTE]
> Without an API key, everything else still works offline (all 535 setups, mod tracks, live telemetry map, lap replay, and My setups).

## In-Game Telemetry Setup

Turn on UDP Telemetry in the game's settings with these values:

| Setting | Value |
| :--- | :--- |
| **UDP Telemetry** | `On` |
| **UDP IP Address** | `127.0.0.1` |
| **UDP Port** | `20778` |
| **UDP Format** | `2025` (works for both F1 25 and F1 26 cars) |

> [!TIP]
> Using **F1 Sound Bridge**? Keep the game on port `20777` and enable UDP forwarding in F1 Sound Bridge to port `20778`.

### Reading the Track Map

Each corner is split into entry (before the apex) and exit (after the apex):

| Colour | Meaning |
| :--- | :--- |
| **Blue** | Understeer (front washing wide) |
| **Orange** | Oversteer (rear stepping out) |
| **Grey** | Balanced |

Session laps stay available while the app is open and clear automatically when you close it.

## Race Hub

During Race and Sprint sessions, the app switches automatically to the **Race Hub** layout:

<img src="docs/preview-race.png" alt="No Risk, Full Push Race Hub at Circuit de Monaco showing pace-loss and tyre-wear map, live vs average battery curve, rain forecast, lap times, and pit-wall AI engineer" width="100%" />

- **Dual-layer corner map:** Red inner road segments show where you are losing pace vs. your best clean pass in the stint, while the outer amber halo highlights corners with the highest tyre wear.
- **Battery management:** F1 26 shows your live battery curve against your clean-lap average (`Live vs avg`) with real straight-line super-clipping zones; F1 25 tracks your multi-lap reserve trend against a circuit-adapted target.
- **Rain & neutralizations:** Tracks the in-game weather forecast and automatically freezes clean pace/ERS averages during Safety Car, VSC, Red Flag, and pit laps.
- **Live Race Engineer:** Switches to parc-fermé mode (strategy, pit timing, battery, and driving adjustments only, with no illegal setup changes).

## Voice Radio

Open **Settings** (gear icon) to enable **Voice radio**, pick your microphone, and bind any keyboard key or controller button (PS4, DualSense, or Xbox).

1. **Tap once** to start talking.
2. **Describe what the car is doing** and in which turn.
3. **Tap again** to stop.

Your message appears in the chat and the engineer replies by voice while you stay on track.

## Mod Tracks & Setup Adaptation

When you pick a mod track, the app compares its corners, straights, braking, and traction with official circuits and gives you a starting setup from the closest match. If your circuit is not listed, choose **Other** and tell the engineer which track you are driving.

With the AI engineer enabled, click **Adjust** on the Setup panel and use the **Race** or **Wet** buttons under *Adapt setup* to adapt a dry Time Trial setup for a race stint or rain.

## Real-World Example: Nurburgring A/B Test

A real F1 26 Time Trial session at Nurburgring showing two rounds of telemetry-guided setup changes, followed by a warmed-up A/B/A validation against the starting setup:

| Phase | Setup changes | Median lap time | Telemetry and impact |
| :--- | :--- | :--- | :--- |
| **Starting setup (cold)** | Front/Rear wing `47 / 21`, Differential on throttle `90%`, Differential off throttle `40%`, Front anti-roll bar `6`, Rear anti-roll bar `12`, Front brake bias `56%` | `1:30.579` | Clear entry understeer in slow (`3.04°`) and medium (`2.82°`) corners. Worst turns: Turn 11 (`+3.4°`), Turn 15 (`+2.8°`), Turn 10 (`+2.4°`). Rear planted (`0.3%` wheel spin, `0%` locking). |
| **Iteration 1** | Differential off throttle `40% -> 25%`, Front anti-roll bar `6 -> 3`, Front brake bias `56% -> 54%` | `1:30.047` | **`-0.532 s`** vs. starting setup. Slow balance dropped to `2.47°` and medium to `2.48°`. Turn 15 entry understeer dropped by `1.5°` (`+5 km/h` apex speed), Turn 2 gained `+6 km/h`, and Turn 5 gained `+10 km/h`. |
| **Iteration 2 (final)** | Front anti-roll bar `3 -> 1`, Rear anti-roll bar `12 -> 15`, Differential on throttle `90% -> 85%` | **`1:29.739`** | **`-0.840 s`** vs. starting setup. Turns 10 and 11 dropped out of Worst turns completely, leaving only downhill heavy braking zones (Turns 1, 5, and 6). Rear stayed stable (`1.2%` wheel spin, `0%` locking). |
| **A/B control (starting setup, warmed up)** | Reverted to the starting setup | `1:30.222` | **`+0.483 s` slower** immediately. The exact same entry understeer returned in Worst turns (Turn 10 `4.7°`, Turn 15 `4.6°`, Turn 2 `4.8°`) and medium-speed balance rose back to `2.76°`. |
| **Final confirmation (final setup, warmed up)** | Returned to Iteration 2 setup | **`1:29.802`** | **`-0.420 s` faster** immediately over the warmed-up starting setup, within `0.063 s` of the Iteration 2 median. |

- **Iterations:** 2 rounds of adjustments (5 sliders changed in total).
- **Driver warm-up effect:** ~`0.35 s` (`1:30.579` cold vs `1:30.222` warmed up on the same starting setup).
- **Verified setup gain:** **~`0.42 s` to `0.48 s` per lap**, confirmed in both directions (tuned -> original -> tuned).

## Credits & License

- Setups from [F1Laps](https://www.f1laps.com/) (each setup links back to its page).
- Track outlines and track data derived from [TracingInsights](https://github.com/TracingInsights) telemetry (MIT).

Released under the [MIT License](LICENSE). Setups belong to their respective authors. This project is not affiliated with EA Sports or Formula 1.
