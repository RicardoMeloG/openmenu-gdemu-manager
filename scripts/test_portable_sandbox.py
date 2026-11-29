"""Clean-Windows smoke test of the portable ZIP inside Windows Sandbox.

The Sandbox is a fresh Windows without Python or previous app data. The guest
extracts the ZIP, runs the executable self-test, starts the app normally, takes
a screenshot of the first start, closes it and checks that the portable `data/`
folder was created. Networking is on, as for a normal user: without it Smart App
Control cannot check the reputation of unsigned files and may block them.
`--no-network` tests that stricter offline case.

    python scripts/test_portable_sandbox.py dist/OpenMenuGDEMUManager-<version>-portable-windows.zip

Results: `build/portable-sandbox/out/` (result.json, self-test-report.json,
first-start.png). This is local evidence for the clean-Windows gate; it does
not replace the physical SD/Dreamcast test.
"""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import windows_sandbox

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'build' / 'portable-sandbox'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('zip', type=Path, help='portable ZIP to test')
    parser.add_argument('--no-network', dest='network', action='store_false', help='disable networking inside the Sandbox')
    parser.add_argument('--disable-smart-app-control', action='store_true',
                        help='switch Smart App Control off inside the Sandbox first, to see whether anything else fails')
    parser.add_argument('--timeout', type=int, default=900, help='seconds before the Sandbox is closed')
    args = parser.parse_args(argv)
    archive = args.zip.resolve()
    if not archive.is_file() or archive.suffix.lower() != '.zip':
        parser.error(f'not a ZIP file: {archive}')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum = archive.with_name(archive.name + '.sha256.txt')
    if checksum.is_file():
        expected = checksum.read_text(encoding='utf-8-sig').split()[0].lower()
        if expected != digest:
            print(f'SHA256 mismatch: {digest} differs from {checksum.name} ({expected}).')
            return 1
    if STAGE.exists():
        shutil.rmtree(STAGE)
    package, guest, out = STAGE / 'package', STAGE / 'guest', STAGE / 'out'
    for folder in (package, guest, out):
        folder.mkdir(parents=True)
    shutil.copy2(archive, package / archive.name)
    shutil.copy2(ROOT / 'scripts' / 'windows_sandbox_portable.ps1', guest / 'portable.ps1')
    mappings = [windows_sandbox.Mapping(package, r'C:\sbx\package'), windows_sandbox.Mapping(guest, r'C:\sbx\guest'),
                windows_sandbox.Mapping(out, windows_sandbox.GUEST_OUT, False)]
    out_dir = windows_sandbox.GUEST_OUT
    command = (f'cmd.exe /c powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\\sbx\\guest\\portable.ps1 '
               f'-Zip "C:\\sbx\\package\\{archive.name}" -Out {out_dir}'
               f"{' -DisableSmartAppControl' if args.disable_smart_app_control else ''} > {out_dir}\\guest.log 2>&1 "
               f'& echo done> {out_dir}\\{windows_sandbox.DONE}')
    try:
        summary = windows_sandbox.run(mappings, command, out, timeout=args.timeout, networking=args.network)
    except windows_sandbox.SandboxError as error:
        print(f'Windows Sandbox: {error}')
        return 1
    result_file = out / 'result.json'
    if not result_file.is_file():
        print('The guest wrote no result.json; see', out / 'guest.log')
        return 1
    result = json.loads(result_file.read_text(encoding='utf-8-sig'))
    self_test = result.get('self_test') or {}
    print(f"ZIP: {archive.name} | SHA256 {digest} ({'matches ' + checksum.name if checksum.is_file() else 'no checksum file'})")
    print(f"Network: {'on' if args.network else 'off'} | Sandbox {summary['elapsed_seconds']} s, "
          f"in the foreground {summary['sandbox_foreground_seconds']} s")
    print(f"Self-test: exit {result.get('self_test_exit')}, version {self_test.get('version')}, startup {self_test.get('startup')}, "
          f"icons {self_test.get('icons')}, errors {self_test.get('errors')}")
    print(f"First start: window {result.get('window_shown')}, alive {result.get('alive_after_start')}, "
          f"closed by {result.get('closed_by')}, data/ created {result.get('data_created')}, screen {result.get('screen')}")
    print('Screenshot:', out / 'first-start.png')
    states = {0: 'off', 1: 'on (enforced)', 2: 'evaluation'}
    print('Smart App Control in the Sandbox:', states.get(result.get('smart_app_control'), result.get('smart_app_control')))
    for blocked in result.get('blocked_files') or []:
        print('Blocked by App Control:', blocked)
    for error in result.get('errors') or []:
        print('FAIL:', error)
    passed = (bool(result.get('passed')) and self_test.get('startup') is True and self_test.get('icons') is True
              and not self_test.get('errors') and self_test.get('sd_scanned') is False and self_test.get('network_requested') is False)
    print('Clean-Windows portable smoke test:', 'PASS' if passed else 'FAIL')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
