"""Compose the GitHub release notes for a CI-built portable ZIP.

Standard library only. Used by .github/workflows/release.yml:

    python scripts/release_notes.py --tag v2.0.0 --zip dist/X.zip \
        --checksum dist/X.zip.sha256.txt --repo owner/name \
        --commit <sha> --run-url <url> --attestation-url <url> --output notes.md

The hand-written docs/RELEASE_NOTES_<tag>.md, when it exists, comes first.
The generated part states the SHA256, how to verify the build provenance and
that the executable has no Authenticode signature.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG_PATTERN = re.compile(r"^v\d+\.\d+\.\d+(-beta\.\d+)?$")


def read_checksum(checksum: Path, zip_name: str) -> str:
    parts = checksum.read_text(encoding="ascii").split()
    if len(parts) != 2 or parts[1] != zip_name or not re.fullmatch(r"[0-9A-Fa-f]{64}", parts[0]):
        raise ValueError(f"{checksum.name} does not describe {zip_name}")
    return parts[0].upper()


def compose(tag: str, zip_name: str, sha256: str, repo: str, commit: str, run_url: str,
            attestation_url: str, manual_notes: str = "") -> str:
    if not TAG_PATTERN.match(tag):
        raise ValueError(f"unexpected release tag: {tag}")
    intro = manual_notes.strip() or f"# OpenMenu GDEMU Manager {tag}"
    attestation = f" Attestation: {attestation_url}" if attestation_url else ""
    return f"""{intro}

## Verify the download / Verifica la descarga

This ZIP was built and tested by GitHub Actions from commit `{commit}` ([workflow run]({run_url})).
It has a signed build provenance attestation.{attestation}

Este ZIP lo construyó y probó GitHub Actions a partir del commit `{commit}`, con una atestación de procedencia firmada.

SHA256 (`{zip_name}`):

```text
{sha256}
```

```powershell
Get-FileHash .\\{zip_name} -Algorithm SHA256
gh attestation verify .\\{zip_name} --repo {repo}
```

`gh attestation verify` confirms that the file is the one this repository's release workflow built.
`gh attestation verify` confirma que el archivo es el que construyó el workflow de release de este repositorio.

## Unsigned executable / Ejecutable sin firma

`OpenMenuGDEMUManager.exe` has no Authenticode signature. Verify the download first.

- **Microsoft Defender SmartScreen** ("Windows protected your PC") can warn on first start: choose **More info** and then **Run anyway**.
- **Smart App Control** (Windows 11) can block it outright, with no option to run it. Windows offers no exception for a single app: the only way to open it is to turn Smart App Control off in **Windows Security > App & browser control > Smart App Control settings**. That lowers the protection for every app, and on some Windows versions Smart App Control cannot be turned back on without reinstalling Windows. Decide whether that is acceptable before changing it.

`OpenMenuGDEMUManager.exe` no tiene firma Authenticode. Verifica primero la descarga.

- **SmartScreen de Microsoft Defender** puede mostrar un aviso al primer inicio: elige **Más información** y luego **Ejecutar de todas formas**.
- **Control inteligente de aplicaciones** (Smart App Control, Windows 11) puede bloquearlo sin opción de ejecutarlo. Windows no permite una excepción para una sola aplicación: la única forma de abrirlo es desactivar el Control inteligente de aplicaciones desde **Seguridad de Windows**, en la sección de control de aplicaciones (en inglés, *App & browser control > Smart App Control settings*). Eso reduce la protección para todas las aplicaciones y, en algunas versiones de Windows, no se puede volver a activar sin reinstalar Windows. Decide si te conviene antes de cambiarlo.

## Before you use it / Antes de usarla

- Make a full backup of the SD card before large operations. / Haz una copia completa de la SD antes de operaciones grandes.
- The app does not include games, BIOS files, commercial game data or SD images. / La aplicación no incluye juegos, BIOS, datos comerciales ni imágenes de SD.
- The bundled GPL OpenMenu base assets are used only to prepare folder `01`. / Los recursos GPL de OpenMenu incluidos solo se usan para preparar la carpeta `01`.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--tag", "--zip", "--checksum", "--repo", "--commit", "--run-url", "--output"):
        parser.add_argument(name, required=True)
    parser.add_argument("--attestation-url", default="")
    args = parser.parse_args(argv)
    zip_path = Path(args.zip)
    sha256 = read_checksum(Path(args.checksum), zip_path.name)
    manual = ROOT / "docs" / f"RELEASE_NOTES_{args.tag}.md"
    notes = compose(args.tag, zip_path.name, sha256, args.repo, args.commit, args.run_url, args.attestation_url,
                    manual.read_text(encoding="utf-8") if manual.is_file() else "")
    Path(args.output).write_text(notes, encoding="utf-8")
    print(f"Release notes written to {args.output} ({'with' if manual.is_file() else 'without'} {manual.name}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
