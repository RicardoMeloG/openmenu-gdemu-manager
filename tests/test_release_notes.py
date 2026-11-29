"""Generated GitHub release notes (scripts/release_notes.py)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts" / "release_notes.py")
release_notes = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release_notes)
HASH = "A" * 64


def test_notes_state_checksum_attestation_and_unsigned_warning(tmp_path):
    zip_path = tmp_path / "OpenMenuGDEMUManager-2.0.0-portable-windows.zip"
    checksum = tmp_path / (zip_path.name + ".sha256.txt")
    checksum.write_text(f"{HASH.lower()}  {zip_path.name}\n", encoding="ascii")
    output = tmp_path / "notes.md"
    assert release_notes.main(["--tag", "v2.0.0", "--zip", str(zip_path), "--checksum", str(checksum),
                               "--repo", "owner/repo", "--commit", "abc123", "--run-url", "https://example.invalid/run",
                               "--attestation-url", "https://example.invalid/att", "--output", str(output)]) == 0
    notes = output.read_text(encoding="utf-8")
    assert notes.startswith("# OpenMenu GDEMU Manager v2.0.0")
    assert HASH in notes
    assert "gh attestation verify .\\" + zip_path.name + " --repo owner/repo" in notes
    assert "https://example.invalid/att" in notes and "abc123" in notes
    assert "no Authenticode signature" in notes and "Smart App Control" in notes
    assert "sin firma" in notes.lower() and "Control inteligente de aplicaciones" in notes


def test_manual_notes_come_first(tmp_path):
    notes = release_notes.compose("v2.0.0-beta.1", "x.zip", HASH, "o/r", "c", "u", "", "# Hand written\n\nText.")
    assert notes.startswith("# Hand written\n\nText.\n\n## Verify the download")


@pytest.mark.parametrize("content", [f"{HASH}  other.zip", "not-a-hash  x.zip", f"{HASH}"])
def test_checksum_must_describe_the_zip(tmp_path, content):
    checksum = tmp_path / "x.zip.sha256.txt"
    checksum.write_text(content, encoding="ascii")
    with pytest.raises(ValueError):
        release_notes.read_checksum(checksum, "x.zip")


@pytest.mark.parametrize("tag", ["2.0.0", "v2.0", "v2.0.0-rc.1", "v2.0.0-beta"])
def test_unexpected_tags_are_rejected(tag):
    with pytest.raises(ValueError):
        release_notes.compose(tag, "x.zip", HASH, "o/r", "c", "u", "")
