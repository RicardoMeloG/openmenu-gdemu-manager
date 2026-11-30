"""Isolate the executable flow test before any configured path is computed.

Standard library only: this runs before config.paths is imported, so the flow
test never reads or writes the portable data folder or the user's profile.
"""
from __future__ import annotations

import os
from pathlib import Path

FLAG = "--flow-test"


class FlowTestPathError(ValueError):
    """The flow-test work folder is unsafe or already holds data."""


def requested_work_dir(argv: list[str]) -> Path | None:
    if FLAG not in argv:
        return None
    index = argv.index(FLAG)
    if index + 1 >= len(argv) or argv[index + 1].startswith("--"):
        raise FlowTestPathError(f"{FLAG} requires an empty work folder")
    return Path(argv[index + 1]).expanduser().resolve()


def prepare_environment(argv: list[str]) -> Path | None:
    """Validate the work folder and point runtime data inside it.

    The folder must be new or empty and must not be a drive root: everything
    the test creates (runtime data, synthetic sources and the stand-in SD)
    stays inside it, so no existing SD, library or setting can be touched.
    """
    work = requested_work_dir(argv)
    if work is None:
        return None
    if Path(work.anchor) == work:
        raise FlowTestPathError(f"{FLAG} cannot use a drive root: {work}")
    if work.exists():
        if not work.is_dir():
            raise FlowTestPathError(f"{FLAG} path is not a folder: {work}")
        if any(work.iterdir()):
            raise FlowTestPathError(f"{FLAG} folder must be empty: {work}")
    work.mkdir(parents=True, exist_ok=True)
    os.environ["OPENMENU_GDEMU_MANAGER_HOME"] = str(work / "runtime")
    os.environ["OPENMENU_GDEMU_MANAGER_DOCUMENTS"] = str(work / "documents")
    return work
