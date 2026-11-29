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
- Run unit tests: `py -m pytest`.
- For import/storage/copy/setup/slot/menu changes, satisfy `docs/VALIDATION_GAME_LAUNCH.md`, including incomplete-source rejection before SD mutations, destination-image validation, and `GDEMU.ini` preservation/reporting.
- Confirm the app version and build version match the intended tag.
- Confirm `THIRD_PARTY_NOTICES.md` still covers bundled tools and assets.
- Run public API integration tests when the API changed:

```powershell
$env:OPENMENU_RUN_INTEGRATION="1"
py -m pytest -m integration
Remove-Item Env:\OPENMENU_RUN_INTEGRATION
```

## Build and smoke test

```powershell
.\scripts\test_release.ps1 -Version 0.2.0-beta.4
```

The script validates:

- unit tests;
- portable ZIP creation;
- required ZIP files;
- absence of `Run-Portable.cmd`;
- executable startup;
- portable `data/` folder creation;
- SHA256 file generation.

For V2 clean-Windows and hardware acceptance, follow
[the external acceptance protocol](V2_EXTERNAL_ACCEPTANCE.md) and record actual
results separately from local tests.

## Clean Windows smoke test (Windows Sandbox)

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

- Tag format: `vX.Y.Z` or `vX.Y.Z-beta.N`.
- Attach the portable ZIP.
- Attach the `.sha256.txt` file.
- Mark beta builds as prerelease.
- Mention that the build is unsigned.
- Mention that users should make a full SD backup before large operations.
- Mention that the app does not include games, BIOS, commercial game data or SD images.
- Mention that the bundled GPL OpenMenu base assets are used only to prepare folder `01`.

## After release

- Download and test the uploaded asset.
- Update screenshots or docs if the UI changed.
- For public repositories, confirm `main` branch protection is enabled.
