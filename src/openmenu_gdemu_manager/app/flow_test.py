"""Flow test for the built executable: the real V2 window and services on synthetic discs.

Run as ``OpenMenuGDEMUManager.exe --flow-test <empty folder>`` (or
``python -m openmenu_gdemu_manager --flow-test <empty folder>``). The folder
holds everything the test creates: runtime data, generated GDI/CDI sources and
a plain folder standing in for the SD card. No drive is discovered or scanned,
sockets are blocked (each attempt is reported), and modal dialogs are recorded
instead of waiting for a person. The report is written to
``<folder>/flow-test-report.json``; the exit code is 0 only when every step passed.

What it proves: the frozen build contains and can run the setup, import,
cover, save, buildgdi rebuild, DAT and scan code paths together. It is not
evidence that a game boots on a Dreamcast: the images are synthetic.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import socket
import sys
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger(__name__)

REPORT_NAME = "flow-test-report.json"
STEP_TIMEOUT_SECONDS = 240
GDEMU_INI = (
    b"; Synthetic GDEMU.ini written by the flow test; it must survive unchanged.\r\n"
    b"open_time = 150\r\n"
    b"detect_time = 150\r\n"
    b"reset_goto = 1\r\n"
)
GAMES = {
    "gdi": {"product": "T-99901", "title": "OPENMENU FLOW TEST GDI", "folder": "Flow Test GDI"},
    "cdi": {"product": "T-99902", "title": "OPENMENU FLOW TEST CDI", "file": "Flow Test CDI.cdi"},
    "damaged": {"product": "T-99903", "title": "OPENMENU FLOW TEST DAMAGED", "folder": "Flow Test Damaged GDI"},
}


class StepFailed(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise StepFailed(message)


class Recorder:
    def __init__(self):
        self.steps = []

    @contextmanager
    def step(self, name):
        started = time.monotonic()
        entry = {"name": name, "ok": False, "detail": ""}
        self.steps.append(entry)
        log.info("Flow test step started: %s", name)
        try:
            yield entry
        except Exception as exc:
            entry["detail"] = entry["detail"] or f"{type(exc).__name__}: {exc}"
            if not isinstance(exc, StepFailed):
                entry["traceback"] = traceback.format_exc()
            log.error("Flow test step failed: %s: %s", name, entry["detail"])
            raise
        else:
            entry["ok"] = True
            log.info("Flow test step passed: %s", name)
        finally:
            entry["seconds"] = round(time.monotonic() - started, 2)


class NetworkGuard:
    """Blocks outgoing connections and name lookups, recording each attempt."""

    def __init__(self):
        self.attempts = []
        self._saved = {}

    def install(self):
        guard = self

        def blocked(kind):
            def refuse(*args, **kwargs):
                target = args[1] if kind == "connect" and len(args) > 1 else args[0] if args else ""
                guard.attempts.append({"call": kind, "target": str(target)})
                raise OSError(f"network disabled during flow test ({kind})")
            return refuse

        self._saved = {
            "connect": socket.socket.connect,
            "connect_ex": socket.socket.connect_ex,
            "create_connection": socket.create_connection,
            "getaddrinfo": socket.getaddrinfo,
        }
        socket.socket.connect = blocked("connect")
        socket.socket.connect_ex = blocked("connect")
        socket.create_connection = blocked("create_connection")
        socket.getaddrinfo = blocked("getaddrinfo")

    def uninstall(self):
        if not self._saved:
            return
        socket.socket.connect = self._saved["connect"]
        socket.socket.connect_ex = self._saved["connect_ex"]
        socket.create_connection = self._saved["create_connection"]
        socket.getaddrinfo = self._saved["getaddrinfo"]


class DialogGuard:
    """Records modal dialogs and message boxes instead of blocking on them.

    Message boxes return their default answer; other dialogs are rejected.
    The test then decides which recorded dialogs are expected.
    """

    def __init__(self):
        self.seen = []
        self._saved = []

    def install(self):
        from PySide6.QtWidgets import QDialog, QMessageBox
        guard = self

        def message(kind, default):
            def record(*args, **kwargs):
                texts = [str(arg) for arg in args[1:3]]
                guard.seen.append({"kind": kind, "title": texts[0] if texts else "", "text": texts[1] if len(texts) > 1 else ""})
                return default
            return staticmethod(record)

        def run_dialog(dialog, *args, **kwargs):
            guard.seen.append({"kind": "dialog", "class": type(dialog).__name__, "title": dialog.windowTitle()})
            if isinstance(dialog, QMessageBox):
                return QMessageBox.StandardButton.Ok
            return QDialog.DialogCode.Rejected

        for owner, name, value in (
            (QMessageBox, "critical", message("critical", QMessageBox.StandardButton.Ok)),
            (QMessageBox, "warning", message("warning", QMessageBox.StandardButton.Ok)),
            (QMessageBox, "information", message("information", QMessageBox.StandardButton.Ok)),
            (QMessageBox, "question", message("question", QMessageBox.StandardButton.No)),
            (QMessageBox, "exec", run_dialog),
            (QDialog, "exec", run_dialog),
        ):
            self._saved.append((owner, name, owner.__dict__.get(name)))
            setattr(owner, name, value)

    def uninstall(self):
        for owner, name, value in reversed(self._saved):
            if value is None:
                try:
                    delattr(owner, name)
                except AttributeError:
                    pass
            else:
                setattr(owner, name, value)
        self._saved = []


def wait_until(app, condition, timeout, what):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(0.02)
    app.processEvents()
    if not condition():
        raise StepFailed(f"timed out after {timeout} s waiting for {what}")


def wait_idle(app, window, timeout, what):
    """Wait until no window worker runs, stable for half a second."""
    deadline = time.monotonic() + timeout
    quiet_since = None
    while time.monotonic() < deadline:
        app.processEvents()
        if window.operation_running():
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= 0.5:
            return
        time.sleep(0.02)
    raise StepFailed(f"timed out after {timeout} s waiting for {what}")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(work_dir):
    """Run every step; returns the process exit code (0 only when all passed)."""
    work = Path(work_dir).resolve()
    recorder = Recorder()
    network = NetworkGuard()
    dialogs = DialogGuard()
    started = time.monotonic()
    report = {"mode": "flow-test", "frozen": bool(getattr(sys, "frozen", False)), "executable": sys.executable}
    window = None
    try:
        from .. import __version__
        from ..config.paths import BASE_DIR, DOCUMENTS_DIR
        report.update(version=__version__, python=platform.python_version(), platform=platform.platform())
        # Never run against real runtime data: main() must have isolated it.
        if not (BASE_DIR.is_relative_to(work) and DOCUMENTS_DIR.is_relative_to(work)):
            raise StepFailed(f"runtime data is outside the work folder ({BASE_DIR}); start through the executable or python -m")
        network.install()
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        report["qt_platform"] = app.platformName()
        dialogs.install()
        window = _flow(app, work, recorder, dialogs)
    except Exception as exc:
        if not recorder.steps or recorder.steps[-1]["ok"]:
            recorder.steps.append({"name": "flow_test", "ok": False, "detail": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()})
    finally:
        # Close while the guards are still active, so a close prompt cannot block.
        if window is not None and not window.operation_running():
            window.close()
        dialogs.uninstall()
        network.uninstall()
    unexpected = [seen for seen in dialogs.seen if not _expected_dialog(seen)]
    report.update(
        steps=recorder.steps,
        dialogs=dialogs.seen,
        unexpected_dialogs=unexpected,
        network_attempts=network.attempts,
        network_requested=bool(network.attempts),
        sd_root=str(work / "sd"),
        seconds=round(time.monotonic() - started, 2),
    )
    passed = bool(recorder.steps) and all(step["ok"] for step in recorder.steps) and not unexpected and not network.attempts
    report["passed"] = passed
    (work / REPORT_NAME).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log.info("Flow test finished: passed=%s report=%s", passed, work / REPORT_NAME)
    if not passed:
        # A failed step can leave a worker thread running; do not hang on exit.
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
    return 0


def _expected_dialog(seen):
    # Only dialogs a step marked as expected: the save result and the backup
    # suggestion the app makes once the SD holds games.
    return bool(seen.get("expected"))


def _flow(app, work, recorder, dialogs):
    from PIL import Image
    from ..config.settings import load_settings
    from ..core.models import Candidate
    from ..dreamcast.gdemu_config import inspect_gdemu_config
    from ..dreamcast.image_integrity import validate_source
    from ..dreamcast.metadata import parse_openmenu_ini
    from ..dreamcast.openmenu_dat import BOX_ENTRY_SIZE, ICON_ENTRY_SIZE, extract_dat_cover, normalize_dat_serial, read_dat, read_dat_by_name
    from ..dreamcast.storage_diagnostics import MENU_OPENMENU_COMPATIBLE, ROUTE_EMPTY_SAFE, diagnose_storage
    from ..i18n import set_language
    from ..services.openmenu_rebuilder import OpenMenuRebuilder, validate_rebuilt_slot
    from ..services.sd_slot_transaction import incomplete_slot_transactions
    from ..services.setup_service import install_openmenu_base
    from ..services.transaction_log import read_transactions
    from ..ui.v2.import_games import ImportGamesDialog, clear_inspection_cache
    from ..ui.v2.main_window import MainWindowV2
    from .synthetic_discs import write_cdi, write_gdi

    set_language(load_settings().get("ui", {}).get("language", "en"))
    sources = work / "sources"
    sd = work / "sd"
    checks = work / "checks"

    with recorder.step("synthetic_sources") as step:
        gdi = write_gdi(sources / GAMES["gdi"]["folder"], GAMES["gdi"]["product"], GAMES["gdi"]["title"]).parent
        cdi = write_cdi(sources / "CDI" / GAMES["cdi"]["file"], GAMES["cdi"]["product"], GAMES["cdi"]["title"])
        damaged = write_gdi(sources / GAMES["damaged"]["folder"], GAMES["damaged"]["product"], GAMES["damaged"]["title"], truncate_bytes=7).parent
        validate_source(gdi)
        validate_source(cdi)
        try:
            validate_source(damaged)
        except ValueError:
            pass
        else:
            raise StepFailed("the damaged GDI passed structural validation")
        source_hashes = {
            "gdi": {path.name: sha256(path) for path in gdi.iterdir()},
            "cdi": sha256(cdi),
        }
        step["detail"] = f"GDI {gdi.name}, CDI {cdi.name}, damaged GDI {damaged.name}"

    with recorder.step("setup_empty_sd") as step:
        sd.mkdir()
        (sd / "GDEMU.ini").write_bytes(GDEMU_INI)
        before = diagnose_storage(sd)
        check(before.route_class == ROUTE_EMPTY_SAFE and before.prepare_allowed, f"stand-in SD not offered for setup: {before.route_class} {before.reason}")
        after = install_openmenu_base(sd)
        check(after.write_allowed, f"setup left the SD read-only: {after.reason}")
        check(after.menu_state == MENU_OPENMENU_COMPATIBLE, f"setup menu state: {after.menu_state}")
        validate_rebuilt_slot(sd / "01", expected_items=0)
        check((sd / "GDEMU.ini").read_bytes() == GDEMU_INI, "setup changed GDEMU.ini")
        step["detail"] = f"route {after.route_class}, menu {after.menu_state}"

    with recorder.step("open_window_and_scan") as step:
        window = MainWindowV2(initial_root=sd)
        check(window._v2_ready, "the V2 window did not finish building")
        window.show()
        app.processEvents()
        window.start_scan()
        wait_until(app, lambda: window.diagnostic is not None, STEP_TIMEOUT_SECONDS, "the storage diagnostic")
        wait_idle(app, window, STEP_TIMEOUT_SECONDS, "the first scan")
        check(window.write_allowed, f"window kept the SD read-only: {window.read_only_reason}")
        check(window.games == [], f"empty menu listed {len(window.games)} games")
        configuration = window.diagnostic.configuration
        check(configuration is not None and configuration.status == "valid", f"GDEMU.ini status: {configuration and configuration.status}")
        step["detail"] = f"route {window.diagnostic.route_class}, GDEMU.ini {configuration.status}"

    with recorder.step("import_gdi_and_cdi") as step:
        clear_inspection_cache()
        dialog = ImportGamesDialog(window.settings, window.games, window)
        dialog.selected.connect(window.add_games_from_entries)
        dialog.show()
        dialog.inspect_paths([str(sources)])
        wait_until(app, lambda: not dialog._inspecting and dialog.scan_thread is None, STEP_TIMEOUT_SECONDS, "source inspection")
        rows = {entry.media_type + ":" + Path(entry.source_path).name: (entry, error) for entry, error in zip(dialog.entries, dialog.errors)}
        check(len(dialog.entries) == 3, f"inspection listed {len(dialog.entries)} sources: {sorted(rows)}")
        damaged_rows = [error for entry, error in zip(dialog.entries, dialog.errors) if Path(entry.source_path) == damaged]
        check(damaged_rows and damaged_rows[0], "the damaged GDI was not marked as rejected")
        dialog.select_all()
        selected = [entry for entry, mark in zip(dialog.entries, dialog.checked) if mark]
        check(all(Path(entry.source_path) != damaged for entry in selected), "the damaged GDI could be selected")
        check(sorted(entry.media_type for entry in selected) == ["CDI", "GDI"], f"selection: {[(e.name, e.media_type) for e in selected]}")
        dialog.accept_selection()
        wait_idle(app, window, STEP_TIMEOUT_SECONDS, "games to be prepared")
        dialog.close()
        dialog.deleteLater()
        pending = [game for game in window.games if game.pending_add]
        check(len(pending) == 2, f"{len(pending)} games pending after import")
        products = sorted(game.product_id for game in pending)
        expected = sorted(GAMES[key]["product"].replace("-", "") for key in ("gdi", "cdi"))
        check(products == expected, f"product IDs {products}, expected {expected}")
        step["detail"] = ", ".join(f"{game.slot:02d} {game.name} ({game.product_id})" for game in pending) + f"; rejected: {damaged_rows[0]}"

    with recorder.step("choose_cover") as step:
        gdi_game = next(game for game in window.games if game.product_id == GAMES["gdi"]["product"].replace("-", ""))
        cover = work / "covers" / "flow-test-cover.png"
        cover.parent.mkdir()
        image = Image.new("RGB", (512, 512))
        for x in range(512):
            for y in range(0, 512, 8):
                image.putpixel((x, y), (x // 2, y // 2, 160))
        image.save(cover)
        store = window.cover_host.store
        view = store.view(gdi_game)
        key = store.add_candidate(view, Candidate("local", cover.stem, 100, local_path=str(cover)))
        result = store.choose(view, key)
        check(result == "chosen", f"cover choice result: {result}")
        step["detail"] = f"{cover.name} for slot {gdi_game.slot:02d}"

    with recorder.step("save_to_sd") as step:
        seen_before = len(dialogs.seen)
        check(window.save_changes_to_sd(confirm=False), "save did not start")
        wait_until(app, lambda: any(seen.get("kind") == "information" for seen in dialogs.seen[seen_before:]), STEP_TIMEOUT_SECONDS, "the save result")
        wait_idle(app, window, STEP_TIMEOUT_SECONDS, "the scan after saving")
        after_save = dialogs.seen[seen_before:]
        results = [seen for seen in after_save if seen.get("kind") == "information"]
        check(len(results) == 1, f"expected one save result message, got {after_save}")
        results[0]["expected"] = True
        # With games on a folder that has no registered backup, the rescan
        # suggests one (BackupPromptV2). The guard declines it, as a user
        # choosing "not now" would; the SD itself stays writable.
        for seen in after_save:
            if seen.get("class") == "BackupPromptV2":
                seen["expected"] = True
        check(any(seen.get("class") == "BackupPromptV2" for seen in after_save), "the rescan did not suggest a backup")
        step["detail"] = results[0]["text"].splitlines()[0] + " Backup suggested and declined."

    with recorder.step("verify_game_folders") as step:
        slots = {game.product_id: game for game in window.games}
        details = []
        for key in ("gdi", "cdi"):
            game = slots.get(GAMES[key]["product"].replace("-", ""))
            check(game is not None, f"{key.upper()} game missing after the rescan: {sorted(slots)}")
            folder = sd / f"{game.slot:02d}"
            check(folder.is_dir(), f"slot folder missing: {folder.name}")
            validate_source(folder)
            if key == "gdi":
                copied = {path.name: sha256(path) for path in folder.iterdir() if path.name in source_hashes["gdi"]}
                check(copied == source_hashes["gdi"], f"GDI copy differs from the source in {folder.name}")
            else:
                images = list(folder.glob("*.cdi"))
                check(len(images) == 1 and sha256(images[0]) == source_hashes["cdi"], f"CDI copy differs from the source in {folder.name}")
            details.append(f"{folder.name}: {key.upper()} identical to source")
        check(not (sd / "04").exists(), "the damaged GDI was copied to the SD")
        step["detail"] = "; ".join(details)

    with recorder.step("verify_openmenu_menu") as step:
        diagnostic = diagnose_storage(sd)
        check(diagnostic.write_allowed and diagnostic.menu_state == MENU_OPENMENU_COMPATIBLE, f"menu after save: {diagnostic.menu_state} {diagnostic.reason}")
        validate_rebuilt_slot(sd / "01", expected_items=2)
        extracted = checks / "menu-data"
        extracted.mkdir(parents=True)
        OpenMenuRebuilder()._extract_current_menu(sd / "01" / "disc.gdi", extracted)
        menu = parse_openmenu_ini(extracted / "OPENMENU.INI")
        for key in ("gdi", "cdi"):
            game = slots[GAMES[key]["product"].replace("-", "")]
            entry = menu.get(game.slot, {})
            check(entry.get("name") == game.name, f"OPENMENU.INI slot {game.slot:02d} name {entry.get('name')!r}, expected {game.name!r}")
            check(entry.get("product") == game.product_id, f"OPENMENU.INI slot {game.slot:02d} product {entry.get('product')!r}")
        step["detail"] = f"OPENMENU.INI lists slots {sorted(menu)}"

    with recorder.step("verify_artwork_dat") as step:
        serial = normalize_dat_serial(gdi_game.product_id)
        for name, size in (("BOX.DAT", BOX_ENTRY_SIZE), ("ICON.DAT", ICON_ENTRY_SIZE)):
            entries = read_dat(extracted / name, size)
            names = [entry.name.upper() for entry in entries]
            check(len(names) == len(set(names)), f"{name} has duplicate entries")
            check(serial in names, f"{name} has no entry for {serial}")
        box = read_dat_by_name(extracted / "BOX.DAT", BOX_ENTRY_SIZE)
        decoded = extract_dat_cover(box, serial, checks / "box-cover.png")
        check(decoded is not None, f"BOX.DAT cover for {serial} does not decode")
        with Image.open(decoded) as saved:
            check(saved.size == (256, 256), f"BOX.DAT cover size {saved.size}")
        refreshed = slots[gdi_game.product_id]
        check(not refreshed.has_placeholder_cover, "the rescanned GDI game still shows the placeholder cover")
        step["detail"] = f"BOX.DAT and ICON.DAT hold {serial}; cover decodes at 256x256"

    with recorder.step("verify_gdemu_ini") as step:
        check((sd / "GDEMU.ini").read_bytes() == GDEMU_INI, "GDEMU.ini changed")
        configuration = inspect_gdemu_config(sd)
        check(configuration.status == "valid", f"GDEMU.ini status {configuration.status}")
        step["detail"] = "unchanged byte for byte, status valid"

    with recorder.step("verify_transactions") as step:
        check(incomplete_slot_transactions(sd) == [], "an incomplete slot transaction remains")
        results = [entry.get("result") for entry in read_transactions(sd) if entry.get("operation") == "save_changes"]
        check(results[-2:] == ["pending", "success"], f"save journal results {results}")
        check(diagnose_storage(sd).write_allowed, "the SD is not writable after saving")
        backups = list((work / "documents" / "Backups" / "MenuRebuild").glob("01-before-rebuild-*"))
        check(len(backups) == 1 and (backups[0] / "disc.gdi").is_file(), f"menu 01 backup missing: {backups}")
        step["detail"] = f"journal {results}; menu 01 backed up before replacement"

    return window
