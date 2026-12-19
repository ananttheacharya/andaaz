# Mom's side: capture UX

**Principle:** mom records (or brings a video or link) and talks. No typing, no settings, no units, no ml, no progress bars, no editing. Everything else is set up by the learner who invites her, or handled by the app.

## Flow

```
Home ──► Heads-up (3 tips) ──► Recording (live questions by voice)
     ──► Final dish photo ──► "Saved ✓" ──► later: 0–2 picture questions ──► Recipe card
```

### 1. Home
- One big **Record** button, and a list of her recipes (photo + name).
- Under it, two smaller ways in:
  - **Choose a video**: the phone's photo picker (a video she already took with the camera app).
  - **Paste a link**: a YouTube/Instagram video or a recipe website, taken from the clipboard with one **Paste** button; no typing.
- **Share → Andaaz** from YouTube, Instagram, Chrome or the gallery opens the same flows.
- All three skip the heads-up and recording and go straight to section 4 (dish name, servings, photo). A video goes through the same capture pipeline; a recipe web page is read as text (`POST /captures {source_url}`).

### 2. Heads-up (before every recording; skippable after the first 3 recordings)
Three short cards, each with a picture and spoken aloud in her language (see Languages below):
1. **Place the phone** on the stand or against the wall, facing the stove and counter, so the pan and her hands are in view.
2. **Keep it level and still.** A live level indicator turns green when the phone is steady and level. It is a guide only: Start always works, whatever the indicator shows.
3. **Talk as you cook.** Say what you add and how much, in your own words. **If the phone asks something, just answer out loud, or do what it says** (e.g. "show the katori").

### 3. Recording
- Full-screen camera, one stop/pause button. Pause and resume adds a new part (`parts` in `POST /captures`).
- **Framing nudges, by voice, at most once a minute:** "the pan is out of view", "the phone moved", "too dark".
- **Live questions** (**P1**, owner C; when unsure about what was just added). The P0 path is follow-up questions only (section 5):
  1. On-device event detection (ADD/POUR, as in live mode) fires.
  2. Streaming Transcribe + the unit parser check the last ~5 s of her narration. If she gave a specific quantity, stay silent.
  3. Otherwise ask by voice in her language: "ये आपने कितना डाला?" or, if Nova on keyframes can't identify it, "ये क्या था?". Optionally: "katori camera ko dikhaiye", which triggers a measurement. If ARCore depth can't run alongside the recording, the measurement falls back to the after-upload geometry pass (W7) at that timestamp.
  4. She answers out loud. The answer is stored as a timestamped `author` answer linked to that ingredient moment (witness `w10_live_answers`), and the capture pipeline treats it as the most trusted evidence.
  5. **Prompt cut-out.** The phone's question is also picked up by the recording's audio. The phone logs each prompt's start and end time (`capture.answer.prompt_t_ms` / `prompt_end_t_ms`), and the capture pipeline removes those windows from every transcript (W4–W6) before ASR fusion. Her answer right after the prompt is kept.
- **Rules:** quantity and ingredient identity only; at most 1 question per ~60 s and 5 per recording; wait for a pause (not while YAMNet hears a loud sizzle, during fast hand motion, or while she is speaking); unanswered questions are dropped here and come back after recording.
- **Offline:** recording still works; all questions move to after recording.
- Recording is kept locally at full quality and uploaded in the background (resumable) when she stops.

### 4. End of recording
- Voice prompt: "What's this dish?" Her answer is the `dish_hint`; if she doesn't answer, the name is worked out from the video.
- Voice prompt: "How many people is this for?" Becomes `servings`; estimated if unanswered.
- **Final dish photo:** "Take a photo of the finished dish." One camera screen with a single shutter button and a Skip option. The photo becomes:
  - the recipe's cover image,
  - the **final reference** for the learner (shown in classic mode, and compared against in live mode's last step).
- Then "Saved ✓". She never sees processing status or cost.

### 5. Follow-up questions (only what live questions didn't settle; at most 3, usually 0–2)
- Arrives as a notification: "2 quick questions about your halwa".
- One question per screen: **a large still of that moment** (the sharpest frame nearby, from `frames.parquet`), the question **spoken in her language**, and the text shown small underneath.
- She **holds a mic button and talks**, or taps one of 2–4 photos (e.g. "which bowl was this?"). Tapping the picture plays the ±4 s clip.

### 6. Recipe card (end result)
- When the recipe is ready, she sees it read-only: the final dish photo, ingredients in **her own words** (`said_as`, e.g. "aadhi katori cheeni"), and steps with a picture each.
- A speaker button reads it aloud. Optional "something's wrong" button: she says what's wrong, and it goes through the same answer → patch path as questions.
- No ml or grams on her side; those are for the learner.

## Languages

Polly's Indian voices cover Hindi and Indian English, and streaming Transcribe may not cover every language the plan lists. Check both on Day 0 (new spike s9). For a language without a voice:
- **Fixed prompts** (heads-up cards, the standard questions, end-of-recording prompts) use pre-recorded audio in that language, recorded once by the team.
- **Anything else** falls back to Hinglish speech with the text shown in her language.
- Without streaming Transcribe in her language, live questions are off and everything moves to follow-up questions.

## Hidden from mom

| Item | Handled by |
|---|---|
| Account, family, language | Set once by the learner who invites her. Login is an invite link or phone OTP. |
| `languages[]` | Optional in `POST /captures`; defaults to her profile language. |
| Processing status, witnesses, cost | Learner/admin view only. |
| Units, ml, editing the graph | Never shown. Answers patch the graph automatically. |
| Utensil calibration | Only appears inside a question ("show the katori"), for the bowls that matter. |

## Contract changes (applied in this PR)

- `POST /captures`: `languages[]` optional (default from profile); `dish_hint` and `servings` can arrive after recording (`PATCH /captures/{id}`).
- New: `POST /captures/{id}/final_photo` (presigned upload) → stored as an asset; `recipe_graph.meta.final_photo` (asset ref). Defined in the schema and `docs/api-contract.md`.
- New live messages for capture: `capture.start`, `capture.question` and `capture.answer` (with prompt start/end times for the cut-out). Defined in `schemas/live_protocol.schema.json`.
- `open_questions`: cap at 3 for mom; skip any field already answered live. New fields `asked_during` and `options` (photos to tap).
- Recipe Graph: ingredient `quantity.method: author` with `evidence.t` for live answers.
