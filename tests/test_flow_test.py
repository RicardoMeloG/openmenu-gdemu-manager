"""Executable flow test (`--flow-test`): isolation, synthetic discs and a full run from source.

The release workflow runs the same mode on the frozen OpenMenuGDEMUManager.exe.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from openmenu_gdemu_manager.app.flow_test_env import FlowTestPathError, prepare_environment, requested_work_dir
from openmenu_gdemu_manager.app.synthetic_discs import write_cdi, write_gdi
from openmenu_gdemu_manager.dreamcast.image_integrity import ImageIntegrityError, validate_source
from openmenu_gdemu_manager.dreamcast.rom_library import inspect_source

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_STEPS = [
    "synthetic_sources", "setup_empty_sd", "open_window_and_scan", "import_gdi_and_cdi",
    "choose_cover", "save_to_sd", "verify_game_folders", "verify_openmenu_menu",
    "verify_artwork_dat", "verify_gdemu_ini", "verify_transactions",
]


def clean_environment(tmp_path):
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen",
                       LOCALAPPDATA=str(tmp_path / "localappdata"), USERPROFILE=str(tmp_path / "profile"))
    for key in ("OPENMENU_GDEMU_MANAGER_HOME", "OPENMENU_GDEMU_MANAGER_DOCUMENTS"):
        environment.pop(key, None)
    return environment


def test_synthetic_discs_pass_real_checks_and_damage_is_rejected(tmp_path):
    gdi = write_gdi(tmp_path / "gdi", "T-99901", "FLOW GDI").parent
    cdi = write_cdi(tmp_path / "cdi" / "Flow CDI.cdi", "T-99902", "FLOW CDI")
    damaged = write_gdi(tmp_path / "damaged", "T-99903", "FLOW DAMAGED", truncate_bytes=7).parent
    validate_source(gdi)
    validate_source(cdi)
    with pytest.raises(ImageIntegrityError, match="incomplete sector"):
        validate_source(damaged)
    assert (inspect_source(gdi).product_id, inspect_source(gdi).media_type) == ("T99901", "GDI")
    assert (inspect_source(cdi).product_id, inspect_source(cdi).media_type) == ("T99902", "CDI")


def test_flow_test_environment_points_runtime_data_inside_work_folder(tmp_path, monkeypatch):
    # setenv first so monkeypatch restores both variables after the test even
    # when they were absent; prepare_environment writes os.environ directly.
    for key in ("OPENMENU_GDEMU_MANAGER_HOME", "OPENMENU_GDEMU_MANAGER_DOCUMENTS"):
        monkeypatch.setenv(key, "placeholder")
        monkeypatch.delenv(key)
    work = tmp_path / "new"
    assert prepare_environment(["app", "--flow-test", str(work)]) == work.resolve()
    assert os.environ["OPENMENU_GDEMU_MANAGER_HOME"] == str(work.resolve() / "runtime")
    assert os.environ["OPENMENU_GDEMU_MANAGER_DOCUMENTS"] == str(work.resolve() / "documents")
    assert prepare_environment(["app"]) is None


@pytest.mark.parametrize("case", ["non_empty", "file", "missing_value", "drive_root"])
def test_flow_test_refuses_unsafe_work_folders(tmp_path, monkeypatch, case):
    monkeypatch.setenv("OPENMENU_GDEMU_MANAGER_HOME", "untouched")
    if case == "non_empty":
        (tmp_path / "existing.txt").write_text("keep", encoding="utf-8")
        argv = ["app", "--flow-test", str(tmp_path)]
    elif case == "file":
        target = tmp_path / "file.bin"
        target.write_bytes(b"x")
        argv = ["app", "--flow-test", str(target)]
    elif case == "missing_value":
        argv = ["app", "--flow-test"]
    else:
        argv = ["app", "--flow-test", Path(tmp_path.anchor).as_posix()]
    with pytest.raises(FlowTestPathError):
        prepare_environment(argv)
    assert os.environ["OPENMENU_GDEMU_MANAGER_HOME"] == "untouched"
    if case == "non_empty":
        assert [path.name for path in tmp_path.iterdir()] == ["existing.txt"]


def test_requested_work_dir_is_resolved(tmp_path):
    assert requested_work_dir(["app", "--flow-test", str(tmp_path / "x")]) == (tmp_path / "x").resolve()


def test_non_empty_work_folder_exits_before_touching_it(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "keep.txt").write_text("keep", encoding="utf-8")
    process = subprocess.run([sys.executable, "-m", "openmenu_gdemu_manager", "--flow-test", str(work)],
                             cwd=ROOT, env=clean_environment(tmp_path), capture_output=True, text=True, timeout=60)
    assert process.returncode == 2
    assert "must be empty" in process.stderr
    assert [path.name for path in work.iterdir()] == ["keep.txt"]
    # Rejected before logging started: no runtime folder was created anywhere.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["work"]


def test_flow_refuses_to_run_without_isolated_runtime_data(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    code = "import sys; from openmenu_gdemu_manager.app.flow_test import run; sys.exit(run(sys.argv[1]))"
    process = subprocess.run([sys.executable, "-c", code, str(work)], cwd=ROOT, env=clean_environment(tmp_path),
                             capture_output=True, text=True, timeout=120)
    assert process.returncode == 1
    report = json.loads((work / "flow-test-report.json").read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert "outside the work folder" in report["steps"][-1]["detail"]
    assert not (work / "sd").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="buildgdi.exe is a Windows tool")
def test_full_flow_from_source_passes_without_network_or_dialog_waits(tmp_path):
    work = tmp_path / "flow"
    process = subprocess.run([sys.executable, "-m", "openmenu_gdemu_manager", "--flow-test", str(work)],
                             cwd=ROOT, env=clean_environment(tmp_path), capture_output=True, text=True, timeout=300)
    report = json.loads((work / "flow-test-report.json").read_text(encoding="utf-8"))
    failed = [step for step in report["steps"] if not step["ok"]]
    assert process.returncode == 0, (failed, report["unexpected_dialogs"], process.stderr[-2000:])
    assert report["passed"] is True and report["frozen"] is False
    assert [step["name"] for step in report["steps"]] == EXPECTED_STEPS
    assert report["network_attempts"] == [] and report["unexpected_dialogs"] == []
    # Everything the run created stays inside the work folder.
    assert not (tmp_path / "localappdata").exists() and not (tmp_path / "profile").exists()
