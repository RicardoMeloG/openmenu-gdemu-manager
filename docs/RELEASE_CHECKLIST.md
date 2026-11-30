# Release checklist

## Before building

For V2, run `python scripts/validate_v2.py` and
`python scripts/validate_v2.py --check-docs`. Review `docs/OPENMENU_V2.md`,
`docs/V2_VALIDATION.md` and `docs/V2_PORTABLE_VALIDATION.md`. V1 hardware reports
do not satisfy the V2 clean-Windows, provider, CDI-integrity or physical launch gates.

On Windows, `validate_v2.py` runs its real-window pass (native Qt at the system
DPI) inside Windows Sandbox when it is available, at the same time as the
offscreen passes, so test windows do not appear on the desktop or take the
keyboard. Only one Windows Sandbox can run at a time: close any open Sandbox
first. The guest reuses this computer's Python environment, mapped read-only,
and switches Smart App Control off inside the disposable Sandbox only, because it
would block the unsigned numpy and Pillow modules. The guest uses the host DPI, but Windows Sandbox picks its own desktop size
(about 80% of the monitor), so window-fit checks run against a smaller screen.
Use `--no-sandbox` to run that pass on the local desktop as before, and
`--sandbox` to require the Sandbox. The Sandbox window may still take the focus
or show for a few seconds while it starts; afterwards it stays minimized, and
the script closes it when the pass ends.

- Confirm the repository is clean: `git status --short`.
- Confirm no credentials, ROMs, BIOS files, SD backups, logs or cache files are staged.
- Run unit tests: `py -m pytest` (the release workflow runs them again on GitHub).
- For import/storage/copy/setup/slot/menu changes, satisfy `docs/VALIDATION_GAME_LAUNCH.md`, including incomplete-source rejection before SD mutations, destination-image validation, and `GDEMU.ini` preservation/reporting.
- Confirm the app version and build version match the intended tag.
- Confirm `THIRD_PARTY_NOTICES.md` still covers bundled tools and assets.
- Run public API integration tests when the API changed:

```powershell
$env:OPENMENU_RUN_INTEGRATION="1"
py -m pytest -m integration
Remove-Item Env:\OPENMENU_RUN_INTEGRATION
```

## Official build (GitHub Actions)

The published ZIP is built by GitHub, not on a personal PC:
[`.github/workflows/release.yml`](../.github/workflows/release.yml) runs on a
fresh `windows-latest` virtual machine and attaches a signed build provenance
attestation, so anyone can check which repository, workflow and commit produced
the file.

| Job | Runner | What it proves |
| --- | --- | --- |
| `tests` | Windows | Full pytest suite with the offscreen Qt backend (JUnit report kept as an artifact). |
| `ui-windows` | Windows | V2 UI flows (`test_v2_workflows.py`, `test_v2_dialogs.py`, `test_v2_preparation.py`) on the real Windows Qt backend; screenshots kept as an artifact. |
| `build` | Windows | `scripts/test_release.ps1 -SkipTests`: portable build, ZIP contents and SHA256, then the executable checks below on a fresh extraction of the ZIP. |
| `attest` | Ubuntu | Re-checks the ZIP against its SHA256 file and runs `actions/attest-build-provenance` on it. Only this job has `id-token: write` and `attestations: write`. |
| `draft-release` | Ubuntu | Tags only. Requires the tagged commit on `main` (or `develop` for a beta), writes the notes with `scripts/release_notes.py` and creates a **draft** release with the ZIP and `.sha256.txt`. Only this job has `contents: write`. |

Executable checks (`build` job, also run by a local `test_release.ps1`), on the
`OpenMenuGDEMUManager.exe` extracted from the final ZIP:

1. Normal start: the window stays open and creates the portable `data/` folder.
2. `--self-test report.json`: V2 window and icons, no errors, no SD scan, no
   network. On a release tag, the reported version must equal the tag
   (`v2.0.0` requires version `2.0.0` in `pyproject.toml` and `_metadata.py`).
3. `--flow-test <empty folder>`: the real V2 window and services, on generated
   discs, in a temporary folder that stands in for the SD. It prepares the empty
   folder with the OpenMenu base, imports a GDI and a CDI through the import
   dialog (a truncated GDI must be rejected), chooses a cover, saves, and then
   checks: copied images identical to their sources, `OPENMENU.INI` names and
   product IDs inside the rebuilt menu `01`, the cover in `BOX.DAT` and
   `ICON.DAT`, `GDEMU.ini` unchanged byte for byte and still valid, a completed
   transaction journal and the menu backup. Sockets are blocked during the run
   and modal dialogs are recorded; the test fails on any network attempt or
   unexpected dialog. Runtime data stays inside the work folder, which must be
   new or empty. Report: `<folder>/flow-test-report.json`.

The GitHub runner is a clean, disposable Windows VM, so the `build` job is the
clean-Windows smoke test for the automated checks above; Windows Sandbox is not
needed there. It does not replace the manual steps of the
[external acceptance protocol](V2_EXTERNAL_ACCEPTANCE.md) (languages, display
scaling, providers) or the hardware checks: the generated discs do not boot.

Not covered on the runner: Smart App Control (the runner does not enforce it,
unlike a new Windows 11 installation or Windows Sandbox), real SD cards and FAT32
removable drives (the stand-in SD is a folder on a fixed disk), online providers,
and Dreamcast/GDEMU launch.

### Rehearse without a release

Run the workflow by hand (Actions > Release build > Run workflow, choosing the
branch) or:

```powershell
gh workflow run release.yml --ref develop -f label=rehearsal-1
gh run watch
```

GitHub accepts a manual run only once `release.yml` exists on the default branch
(`main`); before that the API answers `workflow release.yml not found on the
default branch`. The first rehearsals therefore ran on pushes to
`ci/release-build` through a temporary branch filter, removed before the PR.

A manual run builds, tests and attests the ZIP (named after the label) but never
creates a release. Download its artifacts (`portable`, `executable-evidence`,
`ui-windows`, `junit-offscreen`) from the run page. Its attestation is real and
names the branch, so check the source ref when verifying a release.

### Release

```powershell
git tag -a v2.0.0 -m "chore(release): v2.0.0"
git push origin v2.0.0
```

The tag must match the app version. Put hand-written notes in
`docs/RELEASE_NOTES_<tag>.md` before tagging; the workflow places them first and
adds the SHA256, the verification commands and the unsigned-executable notice.
Review the draft on GitHub and publish it by hand. The workflow never publishes.

### Verify a downloaded build

```powershell
Get-FileHash .\OpenMenuGDEMUManager-2.0.0-portable-windows.zip -Algorithm SHA256
gh attestation verify .\OpenMenuGDEMUManager-2.0.0-portable-windows.zip --repo RicardoMeloG/openmenu-gdemu-manager
```

The hash must equal the `.sha256.txt` asset and the release notes. To require the
build to come from the release tag and workflow, add
`--source-ref refs/tags/v2.0.0 --signer-workflow RicardoMeloG/openmenu-gdemu-manager/.github/workflows/release.yml`.

### Signing

`OpenMenuGDEMUManager.exe` has **no Authenticode signature** in this version. The
provenance attestation proves where the ZIP was built; it is not a code signature
and Windows does not read it. SmartScreen can warn on first start (More info >
Run anyway). Smart App Control can block the executable outright and offers no
per-app exception; the only way to open it is turning Smart App Control off,
which lowers protection for every app and on some Windows versions cannot be
undone without reinstalling Windows. The release notes state this in English and
Spanish (`scripts/release_notes.py`).

## Local build and smoke test

```powershell
.\scripts\test_release.ps1 -Version 2.0.0
```

The same script the `build` job uses. Locally it also runs pytest first
(`-SkipTests` skips it; `-PythonExecutable` chooses the interpreter). It validates:

- unit tests;
- portable ZIP creation and its SHA256 file;
- required ZIP files, and no `Run-Portable.cmd`, `data/` or `local-artifacts/`;
- on a fresh extraction of the ZIP: normal start and portable `data/` folder
  creation, `--self-test`, version match for a release label, and `--flow-test`.

Reports go to `dist/release-evidence-<version>/`. The flow test opens the V2
window briefly. A local build is for testing; publish only the GitHub build.

For V2 clean-Windows and hardware acceptance, follow
[the external acceptance protocol](V2_EXTERNAL_ACCEPTANCE.md) and record actual
results separately from local tests.

## Clean Windows smoke test (Windows Sandbox)

Run it on the GitHub-built ZIP (from the run's `portable` artifact or the draft
release). It is the automated check that sees Smart App Control, which the
GitHub runner does not enforce.

```powershell
python scripts/test_portable_sandbox.py dist\OpenMenuGDEMUManager-<version>-portable-windows.zip
```

The script checks the ZIP against its `.sha256.txt` file, then opens a fresh
Windows Sandbox without Python or previous app data. Networking is on, as for a
normal user (`--no-network` for an offline run). Inside the Sandbox it:

- extracts the ZIP into a folder whose path has spaces and non-ASCII characters;
- checks the required files;
- runs `OpenMenuGDEMUManager.exe --self-test` and requires the expected report
  (startup and icons true, no errors, no SD scan, no network request);
- starts the app normally, waits for its window and keeps a screenshot of the
  first start;
- closes the app and confirms that the portable `data/` folder was created.

Results are written to `build/portable-sandbox/out/`: `result.json`,
`self-test-report.json` and `first-start.png`. Review the screenshot and record
the result in `docs/V2_PORTABLE_VALIDATION.md`.

Windows Sandbox enforces Smart App Control, as a new Windows 11 installation can.
An unsigned file without reputation can be blocked there; the script lists the
blocked files. Record a block as a release finding, not as a test-harness
failure. Then run again with `--disable-smart-app-control` (only inside the
Sandbox) to check the rest of the smoke test. This automated smoke test covers
steps 1, 2 and 4 of the clean-Windows protocol, plus first start. The manual
steps of that protocol (languages, display scaling, screens and providers)
remain separate.

## Manual checks

- Download the ZIP from GitHub Releases, not from local `dist/`.
- Extract it into a new folder.
- Run `OpenMenuGDEMUManager.exe`.
- Confirm Windows warning text is acceptable for an unsigned beta.
- Confirm the setup wizard renders correctly.
- Confirm online sources show OpenMenu Cover API enabled.
- Confirm a cover search works.
- Confirm a clean SD or clean folder can be prepared with an OpenMenu base template.
- Confirm an existing OpenMenu SD scans and shows covers already stored in the SD DAT files.
- Confirm save with only cover changes rebuilds OpenMenu and the SD still boots.
- Confirm save with add/remove game changes compacts slots and the SD still boots.
- Confirm removed games are moved to `_openmenu_gdemu_manager/trash/`.
- Confirm `_openmenu_gdemu_manager/transactions.jsonl` records the operation.
- Confirm Product ID repair prompts do not appear after a clean add/remove/rescan cycle.
- Confirm no personal paths, credentials or private data appear in screenshots.

## Hardware checks

- Boot OpenMenu on Dreamcast/GDEMU after a rebuild.
- Confirm the game list appears with expected titles.
- Confirm covers appear for changed games.
- Launch at least one structurally verified complete existing game and one newly added verified complete game; confirm a playable screen, not only that OpenMenu boots.
- Record relevant `GDEMU.ini` settings and image identity/hash alongside the console result.
- Mark hardware launch validation pending if no console test was performed; never infer it from passing PC tests.
- For large operations, rescan the SD on PC after the console test and confirm no coherence warning remains.
- With more than 126 games (folders beyond 127, allowed since the cap moved to 999), confirm OpenMenu lists every game and that one game in a folder above 127 launches.

## GitHub release

- Tag format: `vX.Y.Z` or `vX.Y.Z-beta.N`, on `main` (a beta may also be on `develop`).
- The `Release build` workflow attaches the portable ZIP and its `.sha256.txt`,
  marks beta tags as prerelease and creates the release as a draft.
- Check that the draft notes include the hand-written notes, the SHA256, the
  `gh attestation verify` command and the unsigned-executable / Smart App Control notice.
- Mention that users should make a full SD backup before large operations.
- Mention that the app does not include games, BIOS, commercial game data or SD images.
- Mention that the bundled GPL OpenMenu base assets are used only to prepare folder `01`.
- Publish the draft by hand only after the manual and hardware checks above.

## After release

- Download the uploaded asset, verify it with `gh attestation verify` and test it.
- Update screenshots or docs if the UI changed.
- For public repositories, confirm `main` branch protection is enabled.
