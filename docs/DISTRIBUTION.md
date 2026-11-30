# Distribution

This project is intended to be distributed as a portable Windows build.

## Portable Windows build

From a clean checkout:

```powershell
py -m pip install -e ".[dev]"
py -m pytest
$Version = "0.2.0-beta.4"
.\scripts\build_portable.ps1 -Version $Version
```

The script creates:

- `dist/OpenMenuGDEMUManager-Portable/`
- `dist/OpenMenuGDEMUManager-<version>-portable-windows.zip`

Users should launch `OpenMenuGDEMUManager.exe`. The portable executable keeps settings, logs, cache, cover inbox and backups inside the portable folder instead of `%LOCALAPPDATA%`.

## Release candidate workflow

For a public beta, prefer a prerelease tag such as `v0.2.0-beta.4`.

Before publishing:

- run normal tests with no network dependency;
- run public Cover API integration tests only when the API or cover provider behavior changed;
- build the portable ZIP from a clean checkout;
- test the ZIP in a clean Windows VM with no Python installed;
- test at least one real SD workflow: scan, save covers, add/remove games, rebuild OpenMenu and rescan.

## Bundled rebuild tool

OpenMenu rebuilds use the bundled `buildgdi.exe` tool from GDIbuilder. Keep the binary, expected version and notices aligned:

- `third_party/buildgdi/buildgdi.exe`
- `THIRD_PARTY_NOTICES.md`
- `src/openmenu_gdemu_manager/config/settings.py`

Do not replace this binary silently. Any upgrade should be tested on a real SD before a public release.

## Updates

The app checks GitHub releases on startup and picks the highest available version, including beta prereleases. If a newer version exists, it prompts the user and opens the release page so they can download the new portable ZIP.

This app does not self-replace its executable. That keeps update behavior simple and avoids writing over a running program.

## Release checklist

The official ZIP is built by the `Release build` GitHub Actions workflow
(`.github/workflows/release.yml`), not on a personal PC. Pushing a `vX.Y.Z` or
`vX.Y.Z-beta.N` tag runs the tests, builds the ZIP, tests the executable from
it, attests its build provenance and creates a **draft** release with the ZIP
and `.sha256.txt`. Publish the draft by hand. Users can check the download with
`gh attestation verify <zip> --repo RicardoMeloG/openmenu-gdemu-manager`.
The executable is not Authenticode-signed; the notes say so and explain the
SmartScreen and Smart App Control behavior. Details:
[RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).

- Run tests on Windows.
- Add hand-written notes as `docs/RELEASE_NOTES_<tag>.md` and any migration warnings.
- Push the tag; the workflow attaches the ZIP and `.sha256.txt` and marks beta builds as prerelease.
- Review and publish the draft release.

Do not include ROMs, BIOS files, game images, SD backups, generated reports, logs, cache folders or private API credentials.
