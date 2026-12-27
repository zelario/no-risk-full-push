# F1 26 Tuning Guide

Applies only to the 2026 cars (2026 Season Pack). Never use it for F1 25.
Sources: [Traxion review](https://traxion.gg/f1-25-2026-season-pack-review/), [GO Setups](https://gosetups.gg/blog/f1-25-2026-season-pack-whats-new/) and the setups in `setups_f1_26.csv`.

## What is different from F1 25
- **Setups do not carry over.** Cars, rules and tyres changed enough to need new baselines. The slider ranges are the same.
- **Power is split about 50/50** between engine and battery, so running out of charge costs a lot of speed on straights.
- **Active aero replaces DRS.** Wings are in Cornering Mode by default. Straight Mode lowers drag in fixed zones, on every lap, only at full throttle.
- **No active aero at Monaco.**
- **Cars are about 30 kg lighter** and feel more reactive. Traction is more stable, but still needs a progressive throttle.

## Rule out driving and energy first
- Slow on a straight may be an empty battery or a missed Straight Mode, not too much wing.
- Lifting early before a corner closes Straight Mode, which also looks like missing top speed.
- Because Straight Mode flattens both wings on straights and MGU-K deployment tapers at high speed, dropping wing levels often adds little or no top speed once you reach the track's Straight Mode ceiling. Always verify `top_speed` across earlier setups before trimming more wing: if lower wings added 0 to 1 km/h and hurt cornering grip, bring wing back up with a clear front-to-rear split.

## Symptom to first change
The slider effects are general car behaviour and are assumed to work as in F1 25. This table is a starting point, not measured data. Prefer what the F1 26 setups of similar tracks do.

| Symptom | First changes |
| :--- | :--- |
| Understeer in slow corners | Softer front anti-roll bar, lower off-throttle differential |
| Understeer in fast corners | More front wing |
| Oversteer on entry | Higher off-throttle differential, brake bias forward |
| Oversteer on exit | Lower on-throttle differential, softer rear suspension, softer rear anti-roll bar |
| Oversteer in fast corners | More rear wing or less front wing |
| Front locking | Lower brake pressure, brake bias rearward |
| Rear locking | Brake bias forward |
| Hitting the ground | More ride height, stiffer suspension |
| Slow on straights | Check battery and Straight Mode, then less rear wing |
