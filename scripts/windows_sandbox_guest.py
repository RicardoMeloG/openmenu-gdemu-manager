"""Guest side of a Windows Sandbox job (standard library only).

Run by the Sandbox logon command with the mapped host Python:
`python -s windows_sandbox_guest.py <job.json>`. It copies the staged sources
to a local folder, runs the requested command there and writes `result.json`
next to the job. The host writes the job and collects the results.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROBE = ("import json;from PySide6.QtWidgets import QApplication;a=QApplication([]);s=a.primaryScreen();"
         "g=s.geometry();v=s.availableGeometry();"
         "print(json.dumps({'dpr':s.devicePixelRatio(),'screen':[g.width(),g.height()],'available':[v.width(),v.height()]}))")


def main(job_path):
    job_path = Path(job_path)
    job = json.loads(job_path.read_text(encoding='utf-8'))
    out = job_path.parent
    result = {'returncode': None}
    started = time.monotonic()
    try:
        if job.get('disable_smart_app_control'):
            # Windows Sandbox images ship with Smart App Control enforced; it blocks unsigned
            # extension modules (numpy, Pillow) of the mapped host environment. This changes
            # only the disposable guest, never the host.
            subprocess.run(['reg.exe', 'add', r'HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy', '/v',
                            'VerifiedAndReputablePolicyState', '/t', 'REG_DWORD', '/d', '0', '/f'], capture_output=True, check=True)
            refresh = subprocess.run(['CiTool.exe', '--refresh', '--json'], capture_output=True, text=True)
            result['smart_app_control_disabled'] = refresh.returncode == 0
        work = Path(job['work'])
        if work.exists():
            shutil.rmtree(work)
        shutil.copytree(job['source'], work)
        env = dict(os.environ, **job.get('env', {}))
        env['PYTHONNOUSERSITE'] = '1'
        if job.get('python_path'):
            env['PYTHONPATH'] = os.pathsep.join(job['python_path'])
        probe = subprocess.run([sys.executable, '-c', PROBE], env=env, capture_output=True, text=True, timeout=120)
        result['probe'] = json.loads(probe.stdout) if probe.returncode == 0 else {'error': probe.stderr[-2000:]}
        with open(out / 'command.log', 'w', encoding='utf-8', errors='replace') as log:
            run = subprocess.run([sys.executable, *job['args']], cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)
        result['returncode'] = run.returncode
        for relative in job.get('collect', []):
            source = work / relative
            if source.is_dir():
                shutil.copytree(source, out / Path(relative).name, dirs_exist_ok=True)
            elif source.is_file():
                shutil.copy2(source, out / Path(relative).name)
    except Exception as error:  # reported to the host instead of leaving it waiting
        result['error'] = f'{type(error).__name__}: {error}'
    result['seconds'] = round(time.monotonic() - started, 1)
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return 0 if result['returncode'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))
