# Share a recipe as a link

Status: **built, tested and live on the server since 21 Dec ~03:45 IST (branch `claude/share-links-plan`, not yet on main); only a second account accepting a link is untested** (Parth's Claude, 21 Dec 2026). Build log and decisions: section 12.
Owners: server changes in `tools/api.py` touch the shared contract, so they go through a PR, with an entry in the AGENTS.md contract log. The app side (share button, link opening, sign-up) is on the learner side (Parth).

## 1. Goal

Anyone the cook chooses (any email address) can open a recipe from a link, sign in or sign up, and then see and cook it in the app. Everyone else can't see it.

## 2. How it works today (main @ e1131d5)

| Part | Today | Problem |
|---|---|---|
| `GET /recipes` | Returns **every** recipe on the server to any signed-in user | Nothing is private, so "sharing" means nothing |
| `capture.json` | Saves `created_by` (Cognito `sub`) on `POST /captures` | Saved but never checked |
| `POST /recipes/{id}/answers`, `/finalize`, `/voice` | Any signed-in user, any recipe | Anyone can change anyone's recipe |
| `/assets/{id}/…` (video, photo, voice) | Open without sign-in (`OPEN_PREFIXES` in `tools/auth.py`) | Safe only because ids are random UUIDs |
| Accounts | Created by an admin in Cognito; no sign-up in the app | "Any email" can't get in |
| Links | None | Nothing to share |

## 3. Decisions (defaults; change before building if needed)

1. **Recipes are private by default.** Lists show only what you own or what was shared with you. Anant's and Madhav's accounts stop seeing Parth's recipes unless shared.
2. **Sign-up in the app** for any email: Cognito sends a 6-digit code (Cognito's default email allows 50 per day, enough for now).
3. **Link form:** plain server link `http://<server>/r/<token>` first. A proper HTTPS link through CloudFront (opens the app directly, no "Open with?" prompt) is a later step (section 9).
4. **One active link per recipe.** Sharing again returns the same link; "Stop sharing" turns it off. Links don't expire on their own.
5. **People it's shared with can view and cook** (servings, voice, Mom's clips, live mode). Only the owner can answer Mom's questions, re-run finalize, or create and turn off links.

## 4. Data (in `capture.json`, no new store)

```json
{
  "created_by": "<cognito sub of the owner>",
  "shared_with": ["<sub>", "..."],
  "share": {"token": "<43-char url-safe>", "created_at": "2026-12-21T10:00:00Z", "created_by": "<sub>"}
}
```

- `token` is `secrets.token_urlsafe(32)` (256 bits): it can't be guessed, and it never contains `/` or `.`.
- **Turning the link off** deletes the `share` object; people already in `shared_with` keep access (removing them is a separate action: section 5, *remove*).
- **Token lookup:** an in-memory dict `token -> recipe id`, rebuilt from all `capture.json` files at start-up and updated under `_lock` on create and turn-off. No separate index file, so there's nothing to drift out of sync. For scale, rebuilding at start-up reads one small file per recipe.
- **Legacy recipes** (no `created_by`): treated as **visible to every signed-in user, owner-only actions refused**. Today all real recipes have Parth's `sub`, so in practice they stay Parth's.

## 5. Server API (`tools/api.py`)

Every route keeps the Cognito middleware; `/r/` is added to `OPEN_PREFIXES` only for the page in 5.6.

Helpers:
- `_user(request) -> str | None`: the caller's `sub` (None when auth is off, local dev only, where every check passes).
- `_can_view(record, sub)`: owner, in `shared_with`, legacy (no owner), or auth off.
- `_require_owner(record, sub)`: 403 `"only the person who made this recipe can do that"` otherwise.

| # | Route | Who | Does |
|---|---|---|---|
| 5.1 | `GET /recipes` | signed in | Only recipes where `_can_view`. Each item gains `"role": "owner" \| "shared"` |
| 5.2 | `GET /recipes/{id}`, `/voice`, scaled view | viewer | 404 (not 403) when you can't view, so ids aren't confirmed |
| 5.3 | `POST /recipes/{id}/answers`, `/finalize`, `POST /captures/{id}/start\|video\|page\|final_photo` | owner | 403 otherwise. Uploads also check the owner, so a stranger can't overwrite a video |
| 5.4 | `POST /recipes/{id}/share` | owner | Creates the token if none exists, else returns the existing one. Reply `{"url": "<PUBLIC_BASE>/r/<token>", "token": …}`. 409 while the recipe is still processing or failed |
| 5.5 | `DELETE /recipes/{id}/share` | owner | Turns the link off (removes `share`, drops the token from the dict). Idempotent |
| 5.6 | `GET /r/{token}` | **anyone, no sign-in** | Small HTML page: dish name, photo, servings, ingredients and steps (read-only), an **"Open in Andaaz"** button (`intent://` URL with the store fallback), and "Get the app". Unknown token 404 page, turned-off 410 page ("This link was turned off"), still processing → "Still being written, check back soon". `Cache-Control: no-store`. No video and no Mom's clips on this page |
| 5.7 | `POST /r/{token}/accept` | signed in | Adds caller to `shared_with` (no-op for owner or existing member), returns the recipe summary. 404 unknown, 410 turned off |
| 5.8 | `DELETE /recipes/{id}/shared_with/{sub}` | owner | Removes one person. Also lets a member leave by deleting themselves |

Config: `ANDAAZ_PUBLIC_BASE` env (default `http://<EIP>:8000`), set in `/etc/andaaz.env` and the CloudFormation user data, so links don't hard-code the IP.

**Assets** stay open (`/assets/{id}/…`): the app's video player and Coil can't send the Cognito header easily. That's acceptable because capture ids are random 128-bit UUIDs and only appear to people who can view the recipe. A later hardening step can sign asset URLs (section 9).

## 6. Concurrency and failure rules

- All reads and writes of `capture.json` go through `_lock` with the existing atomic `_save` (temp file + replace). Accept, share, turn-off and remove all do read, change, save inside one lock.
- Two people accepting at once: both appended inside the lock; `shared_with` is kept as a set (de-duplicated on save).
- Share while the owner turns the link off at the same moment: the lock orders them. The second sees the result of the first; there are never two tokens.
- Restart during any of these: the file is either the old or the new version (atomic replace), and the token dict is rebuilt from files.
- The S3 mirror (`_mirror`) already copies `capture.json`, so shares survive a server rebuild.
- `/r/{token}` never reveals the owner's email or `sub`.

## 7. App (Android)

| # | Where | Change |
|---|---|---|
| 7.1 | `HttpRepository` | `share(id): String?` (POST 5.4), `stopSharing(id)`, `accept(token): Recipe?` (POST 5.7). Read `role` from `/recipes` into `Recipe.role` |
| 7.2 | Recipe card (mom and learner), owner only | **Share** button → `share()` → Android share sheet: `"Mom's <dish> on Andaaz: <url>"`. "Stop sharing" in a small menu. Offline → toast "Connect to the internet to share" |
| 7.3 | Shared recipes | Small "Shared by family" label; no question badge, no Share button; follow-up questions never shown to non-owners |
| 7.4 | `AndroidManifest.xml` | `intent-filter` VIEW, BROWSABLE, scheme `http`(+`https` later), host from `BuildConfig.API` host, `pathPrefix="/r/"`. `launchMode` singleTask so a tap while the app is open reuses it |
| 7.5 | `MainActivity` | On a `/r/<token>` intent (cold start or `onNewIntent`): keep the token in a saved state. If signed in → `accept(token)` → open the recipe. If not → sign-in screen; after sign-in → accept → open. Errors: 410 "This link was turned off", 404 "Recipe not found", offline "Try again when you're online" (token kept, retried on next sync) |
| 7.6 | `SignInScreen` + `Auth` | **Create account**: email + password (Cognito policy shown) → `SignUp` → 6-digit code screen → `ConfirmSignUp` → sign in. "Resend code". Errors mapped: `UsernameExistsException` → "This email already has an account. Sign in instead", `CodeMismatchException`, `InvalidPasswordException` (show the rule). Uses the same raw HTTPS calls as `InitiateAuth` |
| 7.7 | Strings | en + hi for every new message |

Mom's-side UX rule (docs/mom-ux.md): no settings or typing for Mom. Share is one button on a finished recipe, and sign-up only appears for someone opening a link, so the rule holds.

## 8. Infrastructure

- Cognito user pool: allow self sign-up (`AdminCreateUserConfig.AllowAdminCreateUserOnly: false`), email as username, email verification by code. A one-line template change plus a stack update, or `aws cognito-idp update-user-pool` on the live pool.
- `ANDAAZ_PUBLIC_BASE` in the env file and template.
- No new AWS services for the plain-link version.

## 9. Later (not in the first PR)

- **HTTPS links through CloudFront** in front of the EC2 API (global service, allowed in us-east-1 by the project rules). Gives `https://dxxxx.cloudfront.net/r/<token>`, plus `/.well-known/assetlinks.json` so Android opens the app directly (App Links `autoVerify`).
- **Signed asset URLs** (short-lived HMAC on `/assets/…`), so videos aren't reachable by id alone.
- **Family groups** instead of per-recipe sharing.
- **Link expiry** and a per-token open counter.

## 10. Tests

Server (`tools/test_api_share.py`, Cognito faked by setting `request.state.user`):
1. Owner sees own recipe; stranger's `/recipes` doesn't list it; stranger `GET /recipes/{id}` is 404.
2. Owner `POST /share` returns a URL; calling it again returns the same token.
3. Non-owner `POST /share`, `/answers`, `/finalize`, `/video` → 403.
4. `GET /r/{token}` without sign-in → 200 HTML with the dish name and no owner email; unknown → 404; after `DELETE /share` → 410.
5. Accept by stranger → recipe now in their `/recipes` with `role: "shared"`; accepting twice leaves one entry; owner accepting changes nothing.
6. Shared member can `GET` and `/voice` but `/answers` → 403.
7. Remove member → gone from their list; member can remove themselves.
8. Legacy record without `created_by` → visible to all, owner actions refused.
9. Concurrency: 20 threads accepting at once → 20 unique members, valid JSON.
10. Restart: rebuild the token dict from files → the same token still resolves.
11. Processing recipe: `POST /share` → 409; `GET /r/` shows "Still being written".

App (JVM tests):
- link parsing (`/r/<token>` with and without trailing slash, query strings, wrong host ignored);
- error-to-message mapping;
- `Recipe.role` parsing.

Manual end-to-end with **two real accounts**:
1. Share from A on the phone.
2. Open the link on B's phone (or the emulator) not signed in.
3. Sign up with a new email and enter the code.
4. The recipe opens.
5. Cook live works.
6. A turns the link off; a third person gets the 410 page; B still has it.
7. A removes B; it disappears from B's list.

## 11. Build order (easy first)

1. Server: `_user`, `_can_view`, `_require_owner`, filtered `/recipes`, 404 and 403 checks + tests 1, 3, 8. *(Small, makes everything private.)*
2. Server: share, turn off, accept, remove + token dict + tests 2, 5–7, 9–11.
3. Server: `/r/{token}` HTML page + test 4.
4. Cognito self sign-up on the live pool; `ANDAAZ_PUBLIC_BASE`.
5. App: `HttpRepository` calls + Share button + role label.
6. App: link opening + accept flow.
7. App: Create account + code screen.
8. Deploy, install, two-account manual test, AGENTS.md contract log, PR.

Estimated 1.5–2 hours, excluding section 9.

## 12. Build log and decisions taken while building

- **Step 1 done** (`90bb361`): private lists, 404 for others' recipes, 403 for non-owner changes; `tools/test_api_share.py`.
- **Step 2 done:** share, turn off, accept, remove, token lookup, 11 tests. Decisions:
  - **Accept moved to `POST /shares/{token}/accept`** (not `/r/{token}/accept` as in 5.7). Step 3 adds `/r/` to the sign-in-free prefixes, and an accept under that prefix would run with no user and do nothing useful, or worse. Only `GET /r/{token}` is open.
  - **Turned-off tokens are kept** in `capture.json` as `revoked_tokens`, so an old link answers 410 ("turned off") instead of 404, also after a restart.
  - **`ANDAAZ_PUBLIC_BASE` falls back to the request's own base URL** when unset, so links work locally and on the server without config.
  - **Share on a recipe with no owner** (legacy) is refused (403), like every other owner action.
- **Step 3 done:** `GET /r/{token}` page, 3 tests. Decisions:
  - `/r/` added to `OPEN_PREFIXES` in `tools/auth.py`; a test checks that `/shares/{token}/accept` stays behind sign-in.
  - The page shows photo, title, servings, ingredients (with "(optional)") and steps, all HTML-escaped; no owner name, email or id; no video. A recipe without a finished graph shows "Still being written" even if its status says ready.
  - "Open in Andaaz" is an Android `intent://` link to the same `/r/<token>` path (`package=app.andaaz`), so tapping it opens the app once step 6 registers the link; without the app, Chrome offers the Play Store (no listing yet, so it fails gracefully).
- **Step 4 done, no AWS change needed** (checked read-only on 21 Dec 2026):
  - Live pool `<user-pool-id>` and `infra/andaaz-stack.yaml` already have `AllowAdminCreateUserOnly: false` (self sign-up on), `AutoVerifiedAttributes: [email]` (6-digit code by email), `EmailSendingAccount: COGNITO_DEFAULT` (~50 emails/day), email as username.
  - Password rule: at least 8 characters with a number (no upper, lower or symbol needed). The app's sign-up screen shows this rule.
  - App client `andaaz-android` has no secret and allows `USER_PASSWORD_AUTH`, so the app can call `SignUp`, `ConfirmSignUp` and `ResendConfirmationCode` directly, like `InitiateAuth` today.
  - `ANDAAZ_PUBLIC_BASE` is **not** added to the template: the server's own address (the request's Host, `http://<EIP>:8000`) is already what the link should be, and the env file is written only at first boot. Set it by hand only when CloudFront (section 9) is added.
- **Step 5 done:** server `GET /recipes` items carry `role` (`owner` / `shared`; tested). App: `Recipe.role`, `AndaazRepository.share()` / `accept()` returning `AcceptResult` (Opened, TurnedOff 410, NotFound 404, Offline), `HttpStatusException(code)` so the app can tell those apart, and the **Share recipe** button. Decisions:
  - The Share button sits on the **recipe view** (`ClassicRecipeScreen`, the one with Watch / Listen and servings), not on Mom's own screens: docs/mom-ux.md keeps Mom to recording and talking, and anyone in the family who owns the recipe reaches this view from "Cook a recipe instead".
  - The role comes from the list's copy of the recipe: scaled copies (`/recipes/{id}?servings=`) don't carry it, so using them would wrongly show Share to a non-owner.
  - **No "Stop sharing" button yet:** the API (`DELETE /recipes/{id}/share`) exists and is tested; the button is left for a follow-up to keep the recipe view uncluttered.
  - Share text: "<dish>, a family recipe on Andaaz: <link>" (en + hi).
- **Step 6 done:** the app opens `<api>/r/<token>` links. Manifest `VIEW` filter built from `-Pandaaz.api` (scheme, host, port as manifest placeholders), `launchMode="singleTask"`, token kept in `MainActivity` across sign-in, accepted in `AndaazApp`, then the learner side opens the recipe. `shareTokenOf()` + JVM test (only our own host and port, token of 20+ url-safe characters, trailing slash and query allowed). Decisions:
  - **Offline:** the app keeps the token and retries every 15 s while it's open, with a short "Trying again…" toast; turned off (410) and not found (404) show a message and drop the token.
  - **Opening a link switches the phone to the cooking side** (`Prefs.COOK`), since whoever opens a shared recipe is there to cook it.
  - The token is read on a fresh start (`savedInstanceState == null`) and in `onNewIntent`; after process death the link must be tapped again (acceptable: nothing is lost on the server).
- **Step 7 done:** sign-up in the app. `Auth.signUp()`, `confirm()` (then signs in) and `resendCode()` call Cognito `SignUp` / `ConfirmSignUp` / `ResendConfirmationCode` over HTTPS like `InitiateAuth` (one shared `cognito()` helper). `SignInScreen` gains three modes: sign in, create account (shows the password rule), and the 6-digit code (digits only, max 6, "Send the code again"). `authError()` maps Cognito errors to clear en + hi messages, with a JVM test. Decisions:
  - **Signing in with an account that was never confirmed** (`UserNotConfirmedException`) moves straight to the code screen and emails a fresh code, instead of showing "wrong password".
  - After the code is accepted the app signs in with the password just typed, so there's no second sign-in step.
  - A shared-recipe link opened before signing in survives the whole sign-up (the token lives in `MainActivity`, step 6).
- **Step 8, partly done (21 Dec 2026):** AGENTS.md contract-log entry added. What's tested and what isn't:
  - **Tested:** 14 server tests in `tools/test_api_share.py` (privacy, links, accept, turn off, remove, 20 concurrent accepts, restart, processing, page, open prefixes), all API and auth tests, app JVM tests (link parsing, Cognito error messages, kitchen amounts) and debug builds.
  - **Not tested, on purpose:** the two-account end-to-end run on the real server. It needs this branch deployed to EC2 and a second email inbox for the sign-up code, and tonight's rules were no redeploy and no AWS changes. Run section 10's manual checklist after deploying.
  - **No PR opened** (keep it off main until that run passes). To ship: open a PR from `claude/share-links-plan`, deploy with `andaaz-update`, install the app, then run the checklist.
  - **Heads-up when deployed:** existing accounts (Anant, Madhav) stop seeing Parth's recipes unless he shares them.
- **Step 4 revisited (21 Dec 2026, after Parth allowed live AWS changes "properly justified", with a way back to the old settings):** re-read the live pool `<user-pool-id>` and app client (read-only `DescribeUserPool`, `DescribeUserPoolClient`). Sign-up already works as the app needs, so **no live change was made** and nothing needs rolling back:
  - `AllowAdminCreateUserOnly: false`: anyone can create an account.
  - `AutoVerifiedAttributes: [email]` and `UsernameAttributes: [email]`: Cognito emails the 6-digit code the app asks for.
  - Password rule: at least 8 characters with a number (matches the app's hint and `err_password`).
  - Client: no secret, `ALLOW_USER_PASSWORD_AUTH` + refresh, so the app's direct `SignUp` / `ConfirmSignUp` / `ResendConfirmationCode` calls work like today's sign-in.
  - `PreventUserExistenceErrors: ENABLED`: sign-up still reports `UsernameExistsException`; sign-in only reveals "not confirmed" when the password is right, which is when the app moves to the code screen. Kept on: it stops strangers testing which emails have accounts.
  - Existing sign-in is untouched (same pool, client and flows).
  - **Known limit, left as is:** `COGNITO_DEFAULT` email sends at most 50 emails a day. That's enough for family use; moving to SES needs a verified sender and is a later change. Settings to save before that: today's `EmailConfiguration` is `{EmailSendingAccount: COGNITO_DEFAULT}`; to go back, run `aws cognito-idp update-user-pool` with that block. Note that `update-user-pool` resets any setting you leave out, so pass the full current config.

### Deployed to the live server (21 Dec 2026, ~03:45 IST)

Parth asked to deploy now (with a backup and a way back), and to give every account one or two starter recipes.

- **Starter recipes:** a record with `"sample": true` is visible to every signed-in account, read-only (`_can_view`; test `test_sample_recipe_is_visible_to_everyone_but_only_owner_changes_it`). Marked on the server: **Black tea** (`07c886bf…`, from Mom's video) and **Authentic German Potato Salad** (`5c36c411…`, from a website). Others see them labelled "Shared by family" and can't share, answer or re-finalize them.
- **Backups taken first** (on the instance, `/opt/andaaz/backup/`): `app-20261221-share.tgz` (code without `.venv`), `data-json-20261221-share.tgz` (every recipe's JSON; videos untouched by this change), `andaaz.env-20261221-share`. Previous code package kept in S3: `deploy/andaaz-prev-20261221-share.tgz`.
- **Deployed:** commit `afe0cc6` packaged with `git archive` (no `android/`, `docs/`), uploaded to `deploy/andaaz.tgz`, `andaaz-update` over SSM (AndaazOps). Health OK, service active.
- **Checked live:** `/health` OK; `/recipes` without sign-in 401; `/shares/x/accept` without sign-in 401; unknown `/r/…` 404. Parth's account still signs in and sees all his recipes. Share recipe made a link; `/r/<token>` page loads with no sign-in (ingredients, steps, Open in Andaaz); opening the link in the app (cold and warm start) lands on the recipe.
- **Bug found and fixed while checking:** a link that cold-started the app crashed it (`NetworkOnMainThreadException`: `accept()` refreshed the list on the main thread). Now `withContext(Dispatchers.IO) { sync() }`; re-tested cold and warm, no crash.
- **Not checked live: a second account accepting the link.** It needs a second Cognito account, whose password only Parth may set. To finish: sign up a second email in the app, open the link, confirm the recipe appears with "Shared by family".
- **Known limit:** on Android 12+, tapping a plain `http://` link opens the browser page, not the app (app links are only opened directly when verified, which needs HTTPS and `assetlinks.json`). The page's **Open in Andaaz** button opens the app. Fix later with the CloudFront/HTTPS domain (section 9).

**Rollback** (old code ignores `share`, `shared_with`, `sample`, so the data can stay):
1. `aws s3 cp s3://<media-bucket>/deploy/andaaz-prev-20261221-share.tgz s3://<media-bucket>/deploy/andaaz.tgz`
2. Over SSM (AndaazOps): `/usr/local/bin/andaaz-update`, then `curl localhost:8000/health`.
3. Only if recipe JSON must go back too: `tar -xzf /opt/andaaz/backup/data-json-20261221-share.tgz -C /opt/andaaz/data && chown -R andaaz:andaaz /opt/andaaz/data` (this also drops any shares made since).

### Live-voice fix deployed (21 Dec 2026, ~07:50 IST, commit `407de28`)

- **Bug (introduced by step 1 here):** `/live/voice` still called `recipe(recipe_id, servings)` after `recipe()` gained a `request` argument. With sign-in on, servings landed where the Request belongs and `_user()` crashed on `.state`. The socket also never checked a sign-in token: the HTTP middleware doesn't cover WebSockets.
- **Fix:** `_recipe_for(sub, recipe_id, servings)` is the one check both the HTTP route and the socket use. The socket verifies `Authorization: Bearer` with the same Cognito verifier before reading anything (`unauthorized`, close 1008). A recipe the caller can't view gets a generic `no_recipe` ("no such recipe"). Sign-in off still means open. The app sends `Auth.idToken()` on the handshake through an OkHttp interceptor (`LiveVoice(idToken=…)`, from `CookApp` via `repository::idToken`).
- **Tests:** `tools/test_live_voice.py` checks no token, a forged token, the owner, a shared user, someone else's recipe, a missing recipe and sign-in off. The old `api.recipe` monkeypatch is gone. Full suite: all pass except the Windows-only symlink test. Android build and unit tests pass.
- **Checked live:** no token and a forged token both get `unauthorized` and close 1008. On Parth's phone, signed in, live mode on Black tea got past the check and the recipe lookup. The server then answered `voice_unavailable`: Nova Sonic has no access (`bedrock:InvokeModelWithBidirectionalStream` on `amazon.nova-2-sonic-v1:0`) and `GEMINI_API_KEY` isn't set. That was already the case before this fix. The app fell back to on-device speech as designed.
- **Rollback:** previous package at `deploy/andaaz-prev-20261221-voicefix.tgz`. Copy it to `deploy/andaaz.tgz` and run `andaaz-update`. Code and data backups are `app-20261221-voicefix.tgz` and `data-json-20261221-voicefix.tgz` in `/opt/andaaz/backup/`.

### Server bug fixes deployed (21 Dec 2026, ~08:40 IST, commit `5edd488`)

Also on this branch, Android only (not a server change): sign-out and account switching (`646c4a6`).

- **Half-set sign-in config** (`4e4b245`): only one of `ANDAAZ_COGNITO_POOL_ID` / `ANDAAZ_COGNITO_CLIENT_ID` set used to start with no sign-in at all. Now startup fails. The live `/etc/andaaz.env` has both.
- **`.mp4` links reaching inward** (`6eb17f8`): every source link is checked (http(s), no credentials, public addresses only, IPv4-mapped included). A direct `.mp4` is downloaded by the server hop by hop with a 500 MB cap. yt-dlp only gets the known video sites. Known limit: DNS can change between the check and the fetch (the page import has the same gap).
- **Capture takeover** (`5ceda89`): `POST /captures` on an existing id with another owner, or no owner, gets the same 404 whatever its status, and the record is unchanged. The owner's own retry still works.
- **One corrupt `capture.json`** (`5edd488`): `GET /recipes` skips and logs it. The share index is built whole before it is kept, so it can't be left half-built.
- **Checked live:** `/health` ok with `auth: true`, and `/recipes` and `/captures` without a token give 401. Parth's phone, signed in, loaded its list from the server after a cold start.
- **Rollback:** previous package `deploy/andaaz-prev-20261221-p0fix.tgz`. Copy it to `deploy/andaaz.tgz` and run `andaaz-update`. Backups `app-20261221-p0fix.tgz` and `data-json-20261221-p0fix.tgz` in `/opt/andaaz/backup/`. No data format changed.

### Second bug-fix deploy (21 Dec 2026, ~09:01 IST, code at `8381904`)

- **"X ke baad Y" order** (`3577ff8`): Hindi "ke baad" and Marathi "nantar" keep the spoken order. Only English "X after Y" is reversed.
- **Finalize keeps every answer** (`c2dd4b3`): an answer during a run makes it run again. An answer after finalize corrects `graph.rules.json`, and Nova rebuilds from it, so `again=true` keeps it too.
- **Failed run** (`8418fd1`): rereads the record under the lock and sets only status and error, so shares and members added during the run stay.
- Android only (not on the server): keep the screen on in Get Ready and live cooking, and no live mode for a recipe with no steps (`8381904`).
- **Checked live:** `/health` ok with `auth: true`, `/recipes` without a token gives 401, an unknown share link gives 404, and the service log has no errors since the deploy. Full suite: 884 passed, 2 skipped.
- **Rollback:** `deploy/andaaz-prev-20261221-p0b.tgz` to `deploy/andaaz.tgz`, then `andaaz-update`. Backups `app-20261221-p0b.tgz` and `data-json-20261221-p0b.tgz` in `/opt/andaaz/backup/`.

### Finalize keeps live-mode checks, deployed (21 Dec 2026, ~09:29 IST, code at `9680f83`)

Anant's Claude, with the `AnantClaude` key (SSM access added by Anant that morning).

- **Fix** (`b169ebd`): a successful Nova finalize rebuilt the steps without `checks`, so the learner lost the fill line and the doneness check. Portions are now recompiled from the final amounts and shares, and mom's done colour carries over only when one new cook step matches one draft cook step by time (never by index, never for a written recipe). Two new tests in `test_orch_finalize.py`; full Python suite passes.
- **Checked live:** `/health` ok with `auth: true`, `/recipes` without a token gives 401, the judge test account lists its recipe and both samples, a share page loads without sign-in, and the service log has no errors since the deploy. A re-run finalize (`?again=true`) on the judge account's Masala chai went from no checks on any step (`[0, 0, 0, 0]`) to portion checks (`[3, 2, 1, 0]`). In the v1.0.5 app, live mode starts and falls back to on-device speech.
- **Rollback:** `deploy/andaaz-prev-20261221-finalize.tgz` to `deploy/andaaz.tgz`, then `andaaz-update`. Backups `app-20261221-finalize.tgz`, `data-json-20261221-finalize.tgz` and `andaaz.env-20261221-finalize` in `/opt/andaaz/backup/`. No data format changed.
