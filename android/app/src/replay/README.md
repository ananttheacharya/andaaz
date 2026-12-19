# Fill-level replay

The JVM and Android tests run the same `PhoneReplay.verify` assertions with desktop and device OpenCV respectively. Test images are packaged only with tests.

## Sources and limits

The 400 × 336 JPEGs are crops of Parth’s OnePlus 9R captures on 18 December 2026. The recording and screenshots show the **old** app. Its coloured strokes are still in the pixels, so a passing test alone cannot certify a raw CameraX feed.

- `pour000` through `pour105` sample the first 26.5 seconds of the 19:55:20 recording at 4 fps. FFmpeg used `fps=4,crop=400:336:8:350` with JPEG quality 3. `settled` uses the same crop at 29 seconds, without the old lines.
- The empty bowl precedes the first stream at about 2.5 s. Water settles after 7 s, rises again around 18–22 s and stays visibly higher. Hand-read far-wall boundaries in the crops are about y=103 and y=80. The floor remains visible beneath the water. The pouring cup briefly hides the rim around 21 s.
- `shot01` and `shot02` show the same blue pool with and without a live line. `shot04` has a bright false lip line, `shot05` a low reading, `shot06` and `shot09` empty steel and `shot07` and `shot08` blue liquid. The picker obscures most of screenshot 03, so it is excluded. These files contain no measured volume labels.
- The test supplies a 65 ml check (25% of the 260 ml demo katori) to exercise detection on all frames. Production still skips the old 20 ml step. The second pour tests the over-target response under the estimated scale. It cannot establish the true poured volume.

## Run from the Android directory

```
./gradlew :app:testDebugUnitTest
./gradlew :app:connectedDebugAndroidTest
```

The Android test logs engine time under `FillReplay`. This excludes image decode, CameraX conversion, drawing and debug disk writes. The separate pixel test checks both lines against tilted rim masks.

## Live check

On a debug build only, create `cache/fill-trace/enabled` in the app sandbox with `adb shell run-as app.andaaz` to opt in. The analyzer keeps up to 240 JPEGs and corresponding CSV rows in that private directory. Each row records elapsed milliseconds, target and observed capacity fractions, match state, status and analysis time. For numeric logs without images, use a marker named `metrics` instead of `enabled`. Remove the marker after the trial. Keep camera files private.

Open Andaaz → Cook → Masala chai. Set 8 servings for a 168.5 ml target, then open Live and go to step 13. The original 3-serving target of 63.2 ml is below the 65 ml minimum for the demo bowl. Keep only the empty test bowl in view and slowly translate the phone sideways until scanning finishes. Prop it still with the rim and base visible. Check the BowlScan log for the measured radius, depth, sample count and selected capacity before pouring. A failed scan is a fallback, not a measured result.

Tare the scale with the empty bowl. For the 168.5 ml target, pause at 120 g, 168 g and 205 g total room-temperature water if there is enough headroom. Hold each level for several seconds. Expect no live line while empty, then a shortfall, a green match and finally a steady overfill warning. Never fill past the safe capacity of a smaller bowl. Restart live mode for each different bowl. Check that neither stroke crosses the front wall.
