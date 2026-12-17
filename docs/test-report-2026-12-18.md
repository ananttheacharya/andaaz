# Test report, 18 Dec 2026

Branch `claude/ui-themes-and-test-report`, based on `claude/mom-android-ui` at `855f6df`.
Machine: Windows 11, Python 3.12 (uv), run from the repo root with `uv run pytest`.
Nothing was built for this report (no Gradle or Android build).

## Result

| Run | Passed | Failed | Skipped | Time |
|---|---|---|---|---|
| `uv run pytest` | 692 | 2 | 2 | 50 s |
| `PYTHONUTF8=1 uv run pytest` | **693** | **1** | 2 | 50 s |
| `uv run pytest tools` (the mom API bridge) | 5 | 0 | 0 | — |

## Failures

Both failures are Windows-only test issues, not product bugs. Both tests come from `main` (`45fede4`), not from this branch.

1. **`services/capture/tests/test_capture_persist.py::test_bundle_files_are_valid_and_equivalent`**
   `read_text()` without `encoding=` uses the Windows default code page (cp1252) and fails on the UTF-8 graph JSON (`UnicodeDecodeError: 'charmap' codec can't decode byte 0x8d`).
   Passes with `PYTHONUTF8=1`. Fix: `read_text(encoding="utf-8")` in the test (and anywhere else that reads JSON without an encoding).

2. **`services/common/tests/test_common_storage.py::test_local_rejects_symlink_escape`**
   `os.symlink` needs admin rights or Windows Developer Mode (`WinError 1314`).
   Fix: skip on Windows when symlinks can't be created, or turn on Developer Mode on the machine.

## Skipped

- `services/capture/tests/test_capture_preprocess.py:38`: eval clip not downloaded
- `services/capture/tests/test_capture_runner.py:151`: eval clip not downloaded

## Warnings

- `fastapi.testclient`: Starlette says using `httpx` with its test client is deprecated (`httpx2`). Harmless for now.

## Not covered by this run

- The Android app (`android/`) has no unit tests. It was last checked by hand on a OnePlus phone: share a recipe link → dish name → servings → Saved, and the server built "Masala chai" from the website.
- Choose a video and YouTube/Instagram links were not tested on a device.
