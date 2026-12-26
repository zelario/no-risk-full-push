# F1 25 Tuning Guide

Applies only to the 2025 cars. Never use it for F1 26.
Sources: [Traxion setup guide](https://traxion.gg/f1-25-setup-guide/) and the setups in `setups_f1_25.csv`.

## What each slider does
- **Wings:** more wing adds cornering grip and drag. More front than rear moves the balance towards oversteer.
- **On-throttle differential:** higher gives more drive but snaps more easily. Lower is safer out of slow corners.
- **Off-throttle differential:** lower helps the car rotate on entry. Higher makes entry more stable.
- **Camber:** more negative adds grip in corners.
- **Toe:** more front toe sharpens turn-in. Extreme values add tyre heat, wear and drag.
- **Suspension:** softer rear helps traction. This game rewards very stiff front with very soft rear.
- **Anti-roll bars:** stiffer front reduces roll but adds understeer in slow corners. Stiffer rear can cause oversteer, softer rear helps traction.
- **Ride height:** lower is faster until the car hits the ground. More rear height reduces high-speed understeer but adds drag.
- **Brake bias:** forward is more stable but locks the fronts. Rearward rotates more but is less stable.
- **Brake pressure:** 100% stops best. Lower it if the wheels keep locking.
- **Tyre pressure:** lower gives more grip, higher rolls faster. Match nearby setups before experimenting.

## Symptom to first change
Change one thing at a time, in this order, and drive a few laps.

| Symptom | First changes |
| :--- | :--- |
| Understeer in slow corners | Softer front anti-roll bar, lower off-throttle differential |
| Understeer in fast corners | More front wing, more rear ride height |
| Oversteer on entry | Higher off-throttle differential, brake bias forward |
| Oversteer on exit | Lower on-throttle differential, softer rear suspension, softer rear anti-roll bar |
| Oversteer in fast corners | More rear wing or less front wing |
| Front locking | Lower brake pressure, brake bias rearward |
| Rear locking | Brake bias forward |
| Hitting the ground | More ride height, stiffer suspension |
| Slow on straights | Less rear wing first, then front wing to restore the balance |
