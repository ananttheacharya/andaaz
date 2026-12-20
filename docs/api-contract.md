# API contract v1 (frozen end of Day 0; the Android team builds against it)

- **Auth:** Cognito user pool JWT (access token) in `Authorization: Bearer …` on both REST and WebSocket.
- **REST base:** `https://<api-id>.execute-api.us-east-1.amazonaws.com/v1`
- **Schemas:** [`schemas/`](../schemas). A mock-able example graph is at [`schemas/examples/recipe_graph.chai.example.json`](../schemas/examples/recipe_graph.chai.example.json).

## REST

| Method | Path | Body / query | Returns |
|---|---|---|---|
| `GET` | `/me` | — | user, families, `user_utensils` |
| `POST` | `/families` | `{name}` | family |
| `POST` | `/families/{id}/invite` | `{email|phone, role}` | invite |
| `POST` | `/captures` | `{dish_hint?, languages[]?, servings?, parts: n}` (`languages` defaults to the user's profile language) | `{capture_id, upload: [{part, url}]}` (S3 multipart presigned) |
| `POST` | `/captures/{id}/start` | `{arcore_side_data?: bool}` | `{status: "processing"}` |
| `PATCH` | `/captures/{id}` | `{dish_hint?, servings?}` (mom's spoken answers at the end of recording) | capture |
| `POST` | `/captures/{id}/final_photo` | `{content_type}` | `{upload_url, asset_id}` (presigned PUT); becomes `meta.final_photo` |
| `GET` | `/captures/{id}` | — | `{status, progress: {witness: state}, recipe_id?, cost_usd}` |
| `GET` | `/recipes` | `?family_id&q&festival` | list (title, dish, author, status, thumb) |
| `GET` | `/recipes/{id}` | `?version&servings&utensils=mine` | **Recipe Graph** (scaled; `quantity.display` adds "¾ of your blue katori") |
| `GET` | `/recipes/{id}/questions` | — | `open_questions[]` with frame and clip URLs |
| `POST` | `/recipes/{id}/answers` | `{answers: [{question_id, text? , audio_s3?}]}` | `{version, status}` |
| `POST` | `/recipes/import/youtube` | `{url, languages[]}` | `{capture_id}` (P1) |
| `POST` | `/utensils` | `{utensil_class, label, measurement{capacity_ml, diameter_cm, depth_cm, sigma_ml}, photo_s3?}` | user_utensil |
| `GET` | `/assets/{id}` | — | 302 to a presigned GET URL |

Errors are `{"error": {"code": "…", "message": "…"}}` with standard HTTP status codes.

## Live WebSocket

- **URL:** `wss://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/<url-encoded-runtime-arn>/ws?qualifier=DEFAULT`.
- **Headers:** `Authorization: Bearer <jwt>` and `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: <≥33 chars>`.
- **Schema:** messages are JSON text frames defined in [`schemas/live_protocol.schema.json`](../schemas/live_protocol.schema.json).
- **Limits:**
  - **Frames must be 28 KB or less.** The AgentCore limit is 32–64 KB.
  - Connections last 60 minutes at most, so reconnect with the same session ID.
  - Idle connections time out after 15 minutes, so send `ping` every 30 s.

### Binary payloads (JPEG keyframes, depth ROI, PCM audio)
Each binary frame is: a 16-byte header, then a payload of 28,000 bytes or less.
```
offset size field
0      4    magic "ANDZ"
4      1    kind   (1=jpeg, 2=depth_u16_zlib, 3=depth_conf_u8_zlib, 4=pcm16_16k)
5      1    flags  (bit0 = last chunk)
6      2    chunk_index (uint16, big-endian)
8      4    blob_id (uint32, big-endian; refers to a preceding `blob.meta` JSON message)
12     4    payload_length (uint32, big-endian)
```
- **Images and depth:** sent as a `blob.meta` JSON message (with `blob_id`, `kind`, `t_ms` and, for depth, `width/height/intrinsics/pose/plane`) followed by its binary chunks.
- **Audio:** PCM16 16 kHz mono in 100 ms chunks (3,200 bytes), each with `blob_id = 0` and no meta.

### Message flow (happy path)
```
C→S session.start {recipe_id, version, servings, lang, utensils:[…]}
S→C session.ready {session_id, steps:[{id, title, audio_url}], checks:[…]}
C→S kitchen_state {…}            (2–5 Hz)
C→S event {kind:"SHOW", track_id:3}
C→S blob.meta {blob_id:7, kind:"jpeg", t_ms:…} + binary chunks
C→S blob.meta {blob_id:8, kind:"depth_u16_zlib", width:160, height:120, intrinsics:{…}, pose:[…], plane:{…}} + chunks
S→C intervention {severity:"warn", check_id:"s3_sugar_portion", text:"That's about 230 ml — mom used ~150 ml. Take out a third.", audio_url:"…", ref_image_url:"…", overlay:{track_id:3, label:"fill to 65%"}}
C→S user.command {command:"next"}
S→C step.update {step_id:"s4", state:"active", expected_s:600}
…
S→C session.summary {…}
```

## Capture-mode live session (mom's side, P1)

Same WebSocket endpoint as live mode. The phone sends `capture.start` instead of `session.start`, then streams events, keyframes and PCM audio as usual. The runtime may send `capture.question`; the phone plays it and replies with `capture.answer`, including the prompt's start and end times in recording time so the capture pipeline can cut the prompt out of the transcripts. Answers are written to `s3://<bucket>/captures/<capture_id>/witness/w10_live_answers.json`. See [mom-ux.md](mom-ux.md).

## Sharing a recipe (21 Dec 2026, branch `claude/share-links-plan`, live on the server)

Full design, decisions and tests: [share-links.md](share-links.md).

| Method and path | Who | What |
|---|---|---|
| `GET /recipes` | signed in | Only recipes you own, ones shared with you, and old ones with no owner. Each item has `role`: `owner` or `shared` |
| `GET /recipes/{id}`, `/voice` | can view | 404 when you can't view it (the id isn't confirmed) |
| `POST /recipes/{id}/answers`, `/finalize`, `POST /captures/{id}/start\|video\|page\|final_photo` | owner | 403 for someone it's shared with, 404 for anyone else |
| `POST /recipes/{id}/share` | owner | `{"url": "<base>/r/<token>", "token"}`; same link every call; 409 while not ready |
| `DELETE /recipes/{id}/share` | owner | Turns the link off (old link then answers 410); members keep access |
| `POST /shares/{token}/accept` | signed in | Adds you to the recipe; repeat is harmless; 404 unknown, 410 turned off |
| `DELETE /recipes/{id}/shared_with/{member}` | owner, or the member | Removes that person |
| `GET /r/{token}` | anyone, no sign-in | Read-only HTML page with an Open in Andaaz button; 404, 410, or "Still being written" |

`capture.json` gains `shared_with` (list of Cognito subs), `share` ({token, created_at, created_by}) and `revoked_tokens`.

A recipe whose `capture.json` has `"sample": true` is listed for every signed-in account with `role: "shared"` (read-only). Two are marked on the live server.
