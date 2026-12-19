# Learner's side: live cooking UX (plan, not built)

The receiving end: the son or daughter cooks mom's recipe with the phone propped up facing the stove. The app watches, guides step by step, and speaks up only when something matters. This plan covers the screens, every frame overlay, how interruptions work, and what the live protocol still needs.

It builds on `docs/PLAN.md` §3 (live perception tier), `docs/architecture.md` §2–3, and `schemas/live_protocol.schema.json`.

## 1. Principles

1. **No setup chores.** No "scan your bowls" step before cooking. Spoons and standard katoris are known sizes. A bowl gets measured the first time it appears in frame during a portion step, and remembered (Agent Memory) for next time. Explicit calibration stays an optional extra, never a gate.
2. **Mom is the reference, not the app.** Every correction shows **mom's own frame or clip** of that moment. A generated reference picture is used only when her video never showed it (for example, onion cut size seen from the top), is labelled "illustration", and is never used for colour.
3. **Time, heat and amounts lead; colour confirms.** Same ingredients, same method and same time give the same colour within roughly 5–10%. So doneness is judged on time first and colour second, with a tolerance.
4. **Quiet by default.** Silence means "you're doing fine". It speaks for step changes, real mistakes and timers. Never more than one voice line every 6 s.
5. **Hands-free.** Everything works by voice (next, back, repeat, pause, "show me mom", questions), because hands are wet or oily.

## 2. Flow

```
Family recipes ─► Recipe (classic) ─► Cook with Mom
   ─► Set up: place phone ─► Get ready: ingredients check
   ─► Live loop (step by step) ─► Finish: your dish vs mom's ─► Send to Mom
```

- **Recipe (classic):** servings changer, amounts in grams/ml and in mom's words, steps with mom's clips. Works fully offline once loaded. This is also the fallback when live can't run.
- **Set up (≤20 s):** the same "place the phone" guide as mom's side, with a frame guide showing stove and counter in view. A green line when level (a guide only; Start always works).
- **Get ready:** a checklist of ingredients and utensils for the chosen servings, read aloud. "Say ready when you have everything." Optional: hold each item up to the camera to tick it.
- **Live loop:** section 3.
- **Finish:** photo of their dish next to mom's final photo, time taken, the 2–3 moments the app helped with. "Send to Mom" shares the photo; on mom's side it appears as a picture on her Home ("Rohan made your chai"). No ratings, nothing for her to do.

## 3. The live screen

Layers, back to front:

| Layer | What | Always visible? |
|---|---|---|
| Camera | Full-screen preview, the stove and counter | Yes |
| Tracked overlays | Drawn on objects in the frame (section 4) | Only when a check is active |
| Step card (top) | "Step 3 of 6 · Add sugar", a progress bar, the step timer | Yes |
| Mom inset (corner) | Mom's reference frame for the current step; tap or say "show me mom" to play her clip | Yes, small |
| Intervention sheet (bottom) | A correction or question (section 5) | Only during an intervention |
| Voice | Step lines, nudges, answers, in the learner's chosen language (Hinglish default) | — |

The step card advances on its own when the step's `done_when` is met ("Looks done. Say next, or wait 5 seconds"), or when the user says "next". `step.update.state = verifying` shows as "Checking…" for up to 3 s.

## 4. Frame overlays

Each overlay is drawn on a tracked object (`kitchen_state.objects[track_id]`), sticks to it as it moves, and disappears when the check passes or the object leaves the frame for more than 2 s.

| Overlay | When | What it looks like | Data |
|---|---|---|---|
| **Fill line** | Portion step with a bowl or katori | Rim ellipse on the bowl, a dashed target line at the right level, a live fill level that turns green within tolerance | Metrology: rim fit + depth → `fill_target_frac`, live fill ml with σ |
| **Spoon counter** | Adding by spoons | Chips beside the pan: ●●○ "2 of 3 spoons", counted from ADD/POUR events | Event detector + spoon class |
| **Pour meter** | Pouring liquid (water, milk) | A vertical bar beside the vessel filling to a target mark | Depth on vessel ROI, or time × pour rate as a fallback |
| **Cut-size guide** | Chopping step (onion, ginger) | A square grid at mom's piece size over the board; small arrows "smaller" when pieces are too big | `cut_size` check, piece-size estimate on the board plane |
| **Doneness swatch** | Frying, roasting, reducing | Two chips over the pan: yours and mom's at "done", plus a 5-dot match meter | ΔE2000 vs `done_when.color_ref_lab`, gated by the time range |
| **Timer ring** | Any timed step | A ring around the pan filling over mom's time range; green zone = her range | `duration.range`, `timer` messages |
| **Heat hint** | Step with a heat level | A flame icon with low/medium/high from mom's recording. Not measured: it asks "Is the flame on medium?" once | `steps[].heat` |
| **Ingredient tag** | Identity check (unsure what was added) | A label pinned to the item: "Jeera?" with ✓/✗ by voice | Nova 2 Lite on keyframe |
| **Ghost next** | Missing or out-of-order ingredient | A faint outline of the item that should go in now, plus its name | `order` check |
| **Framing guide** | Pan out of view, too dark, steam | Dashed box where the pan should be, an arrow to move the phone; "Too dark" chip | `quality.framing_ok`, exposure, blur |

At most **two overlays at once** (the step's own check, plus the timer ring). Overlay colours come from the theme's overlay colour, which must stay readable on a dark camera view.

## 5. Interruptions

### Severity ladder

| Severity | Example | Voice | Screen | Cooldown |
|---|---|---|---|---|
| `info` | Step done, timer half-way | None, or a soft chime | Step card / overlay changes | — |
| `nudge` | "Thoda aur — about one more spoon" | One short line | Overlay highlights; chip for 4 s | 20 s per check |
| `warn` | "That's a lot of salt. Mom used about half." | Line + mom's clip offered | Bottom sheet: mom's frame, what to do, buttons/voice: "Mom's clip", "Okay" | 20 s per check |
| `urgent` | Burning, boiling over, smoke, an empty pan heating | Immediately, ignores cooldowns | Red frame edge + one big instruction ("Flame band karo") | None |

### Rules (in order)

1. **Hysteresis:** a check must fail for 2+ consecutive readings before it can speak.
2. **J3 speak gate** (Jev) decides speak/don't and the final severity. `urgent` skips the gate.
3. **Spacing:** at least 6 s between any two voice lines; 20 s per check; at most 3 nudges/warns per step.
4. **Don't talk over them:** if the user is speaking, wait (except `urgent`). If YAMNet hears loud frying, use a short chime first, then the line.
5. **Queue:** one active intervention; others queue by severity. A queued one is dropped if its moment passed (the step moved on, or the check now passes): a correction that's too late is worse than none.
6. **Resolve silently:** when the user fixes it (fill line turns green), the sheet closes with a ✓ and no extra speech.
7. **Expects a response:** when `expects_response` is true, the mic opens for 6 s with a listening ring; no answer means "keep going".

### What the user can say (barge-in)

`next`, `back`, `repeat`, `pause`, `resume`, `show me mom` (`play_mom`), `show reference`, `quiet` (only urgent + step changes), `end`, and free questions ("Can I use jaggery?", "Mom ne kitna daala tha?"). J4 routes them: navigation and "repeat mom" use pre-made lines (no model call); quantities go to the recipe graph; "what went wrong / how to fix" goes to Astra.

### Mistakes and recovery

When something already went wrong (too much salt, burnt onions), the sheet says what happened, mom's amount, and one fix from Astra ("add a little more water and tomato, taste after 2 min"), and marks it in the session summary. No blame wording.

### Interruptions from outside the recipe

| Event | Behaviour |
|---|---|
| Phone call, app in background | Pause the session and timers' speech (timers keep counting, with a notification). On return: "We were at step 3, adding sugar. Say next when ready." |
| Network drop | Keep going on device: step card, timers, voice lines (pre-synthesised), framing and fill-line checks. Model checks (identity, doneness by Nova) pause; a small "offline" chip. Resume replays nothing missed except `urgent`. |
| 60-minute stream limit | Silent reconnect with the same `session_id` and `resume_from_t_ms`. |
| User walks away | After 30 s with no hands in frame: pause guidance, keep timers. "Welcome back" on return. |
| Camera blocked, steam, dark | Framing guide; after 10 s, offer classic mode for this step. |
| Battery low | Dim the preview, keep audio; warn once at 15%. |

## 6. What the protocol needs (gaps)

`live_protocol.schema.json` covers most of this. Missing:

1. **`intervention.overlay`** only has `track_id`, `label`, `fill_target_frac`. Add `kind` (`fill_line | spoon_count | pour_meter | cut_grid | swatch | timer_ring | heat | tag | ghost | frame_guide`) plus per-kind fields (count target, grid size mm, swatch Lab values, frame box).
2. **Intervention lifecycle:** `intervention.resolved {id}` (close it silently) and `user.ack {id, answer}` for responses.
3. **`ref_image_kind`:** `mom_frame | generated`, so the app can label illustrations.
4. **`user.command`:** add `quiet` and `help`.
5. **Session pause/resume reasons** (`call`, `background`, `away`) so the server stops speaking but keeps state.

## 7. Open decisions

1. **Bowl calibration:** fully automatic (measure when first seen) as the default? This plan says yes, with the optional "teach your bowls" kept for people who want it.
2. **Generated reference pictures:** only for shape or texture, never colour, and always labelled. OK?
3. **Heat:** ask once per step, or try to estimate from flame colour (unreliable)?
4. **Auto-advance:** move to the next step on detected done, or always wait for "next"?
5. **Voice:** Polly Kajal Hinglish for everything, or mom's own recorded lines where she said them ("bas, ab utaar lo")?

## 8. Build order

- **P0:** live screen with step card, mom inset, timers, voice commands; fill line; spoon counter; doneness swatch; warn sheet; urgent; offline fallback; the protocol additions in section 6.
- **P1:** cut-size grid, pour meter, ingredient tag, ghost next, mistake recovery, finish compare + send to mom.
- **P2:** ingredients check by holding items up, mom's own voice lines.
