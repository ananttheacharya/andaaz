# Repo review, 21 Dec 2026 (suggestions only, nothing changed)

Reviewed the branch the server now runs (`claude/share-links-plan`). Checks run: all Python tests (**851 pass**; one symlink test can't run on Windows without admin rights, see 11), `ruff` (clean outside the notebook), Android build and unit tests, and a live check of the deployed server and app. Most important first.

## Fix soon

1. **The API is plain HTTP, so sign-in tokens travel unencrypted.** The app sends its Cognito token to `http://<server>:8000`, where anyone on the same Wi-Fi could read it. Put HTTPS in front: CloudFront (in `us-east-1`, pointing at the Sydney instance) or a load balancer with an ACM certificate. That also fixes items 2 and 6.
2. **A release build of the app can't reach the server.** Plain HTTP is only allowed in `android/app/src/debug/AndroidManifest.xml`, so a release APK fails every call. Item 1 fixes this. Until then, allow HTTP for just the server's address with a network security config.
3. **Uploads have no size limit.** `_receive` (`tools/api.py`) writes the whole upload to disk, and the page size is only checked afterwards. One signed-in account could fill the instance's 29 GB disk. Count bytes in the loop and stop with 413 past a cap (say 1 GB for a video, 5 MB for a page).
4. **Recipe data lives only on the instance's own disk** (`/opt/andaaz/data`, about 740 MB). There are no snapshots, and replacing the instance (any stack update that changes user data) would lose every recipe, share and answer. Turn on a daily EBS snapshot (Data Lifecycle Manager), or sync `capture.json`/`graph.json` to S3.
5. **Main and the live server have different code.** The server runs `claude/share-links-plan`. Open a PR and merge it so main matches what's deployed, then rebuild phones from main.

## Product gaps

6. **Tapping a share link opens the browser, not the app,** on Android 12 and newer. Android only opens an app straight from a link that's verified, which needs HTTPS plus `/.well-known/assetlinks.json`. For now the page's "Open in Andaaz" button does it. This becomes fixable after item 1.
7. **No second account has accepted a link on the live server yet.** Only Parth can create that account, because he sets its password. Steps: section 10 of `share-links.md`.
8. **Scaled amounts read oddly.** At 3 people Black tea shows "Green cardamom 2.7" and "Water 540 ml" next to "Mom: half cup of water". The live step chip shows "Water · 90 ml" while the ingredient list says 360 ml. Round countable items (cardamom, eggs) to whole numbers or halves, and label step amounts as "this step".
9. **The Hindi titles on quick questions are weak machine translations** (for example "सोम साल्ट"). Show the English line, or the Hindi only when it came from her own words.
10. **Sample recipes say "Shared by family".** They're starter recipes, not shared ones. A `role: "sample"` (server) with its own label (app) would be clearer.

## Small things

11. `test_local_rejects_symlink_escape` fails on Windows without symlink rights. Skip it when `os.symlink` raises.
12. `ruff` reports 5 issues in `notebooks/colab_geometry_worker.ipynb`. Fix them or exclude `notebooks/`.
13. The finish screen says "Cooked in 25 s" after a quick run-through. Show minutes, and hide the line under a minute.
14. Cognito's built-in email sends at most 50 sign-up codes a day. Move to SES before any public launch (see the step 4 notes in `share-links.md`).
15. Port 8000 is open to `0.0.0.0/0` (`AllowedCidr`). Fine while Cognito guards the API. Behind CloudFront, limit it to CloudFront's prefix list.
16. `docs/design/ui-themes.pdf` (4.7 MB) and `docs/screens/andaaz-app-screens.pdf` (2 MB) make every clone bigger. They could live in a release asset or a Drive link instead.
