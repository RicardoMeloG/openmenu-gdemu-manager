import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import windows_sandbox  # noqa: E402
import windows_sandbox_guest  # noqa: E402


def test_config_escapes_paths_and_keeps_only_requested_writes(tmp_path):
    readable = tmp_path / 'a&b'
    readable.mkdir()
    config = windows_sandbox.write_config(
        tmp_path / 'job.wsb',
        [windows_sandbox.Mapping(readable, r'C:\sbx\source'), windows_sandbox.Mapping(tmp_path, r'C:\sbx\out', False)],
        'cmd.exe /c run.cmd > log.txt 2>&1 & echo done> DONE')
    root = ET.parse(config).getroot()
    folders = root.findall('MappedFolders/MappedFolder')
    assert [f.findtext('HostFolder') for f in folders] == [str(readable.resolve()), str(tmp_path.resolve())]
    assert [f.findtext('ReadOnly') for f in folders] == ['true', 'false']
    assert root.findtext('Networking') == 'Disable'
    assert root.findtext('ClipboardRedirection') == 'Disable'
    assert root.findtext('LogonCommand/Command') == 'cmd.exe /c run.cmd > log.txt 2>&1 & echo done> DONE'


def test_networking_is_explicit(tmp_path):
    config = windows_sandbox.write_config(tmp_path / 'job.wsb', [], 'cmd.exe', networking=True)
    assert ET.parse(config).getroot().findtext('Networking') == 'Enable'


def test_python_job_stage_must_stay_inside_build(tmp_path):
    root = tmp_path / 'repo'
    (root / 'build').mkdir(parents=True)
    with pytest.raises(windows_sandbox.SandboxError):
        windows_sandbox.run_python_job(tmp_path / 'elsewhere', root, ['src'], ['-c', 'pass'])
    assert not (tmp_path / 'elsewhere').exists()


def test_guest_runs_job_in_local_copy_and_collects_results(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    (source / 'pkg').mkdir(parents=True)
    (source / 'pkg' / 'value.txt').write_text('42', encoding='utf-8')
    out = tmp_path / 'out'
    out.mkdir()
    script = ("from pathlib import Path;import os;Path('build').mkdir();"
              "Path('build/answer.txt').write_text(Path('pkg/value.txt').read_text()+os.environ['JOB_FLAG'])")
    job = {'source': str(source), 'work': str(tmp_path / 'work'), 'args': ['-c', script],
           'env': {'JOB_FLAG': '!', 'QT_QPA_PLATFORM': 'offscreen'}, 'python_path': [], 'collect': ['build/answer.txt', 'missing']}
    (out / 'job.json').write_text(json.dumps(job), encoding='utf-8')
    assert windows_sandbox_guest.main(out / 'job.json') == 0
    result = json.loads((out / 'result.json').read_text(encoding='utf-8'))
    assert result['returncode'] == 0 and 'error' not in result
    assert result['probe']['dpr'] > 0
    assert (out / 'answer.txt').read_text(encoding='utf-8') == '42!'
    assert (source / 'pkg' / 'value.txt').read_text(encoding='utf-8') == '42'  # source untouched
    assert not (source / 'build').exists()


def test_guest_reports_failures_instead_of_hanging(tmp_path):
    out = tmp_path / 'out'
    out.mkdir()
    job = {'source': str(tmp_path / 'absent'), 'work': str(tmp_path / 'work'), 'args': ['-c', 'pass']}
    (out / 'job.json').write_text(json.dumps(job), encoding='utf-8')
    assert windows_sandbox_guest.main(out / 'job.json') == 1
    result = json.loads((out / 'result.json').read_text(encoding='utf-8'))
    assert result['returncode'] is None and 'error' in result


def test_validation_stage_contains_what_the_visible_pass_needs():
    import validate_v2
    root = validate_v2.ROOT
    assert all((root / entry).exists() for entry in validate_v2.SANDBOX_ENTRIES)
    assert all(Path(test).parts[0] in validate_v2.SANDBOX_ENTRIES for test in validate_v2.VISIBLE_TESTS)
    assert all((root / test).is_file() for test in validate_v2.VISIBLE_TESTS)
    # Personal library data may live at the repository root; only allow-listed sources are staged.
    assert not {'build', 'dist', 'local-artifacts', '.venv', '.git'} & set(validate_v2.SANDBOX_ENTRIES)
