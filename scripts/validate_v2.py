"""Run production regressions/DPI checks and regenerate their public evidence."""
import argparse,hashlib,json,os,shutil,subprocess,sys,threading,xml.etree.ElementTree as ET
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DOC=ROOT/'docs/V2_VALIDATION.md'
VISIBLE_TESTS=['tests/test_v2_workflows.py','tests/test_v2_dialogs.py','tests/test_v2_preparation.py']
SANDBOX_ENTRIES=('src','tests','scripts','docs','third_party','openmenu_gdemu_manager','pyproject.toml')


def source_digest():
    paths=list((ROOT/'src').rglob('*.py'))+list((ROOT/'src').rglob('*.json'))+list((ROOT/'src').rglob('*.svg'))+list((ROOT/'tests').rglob('*.py'))+list((ROOT/'openmenu_gdemu_manager').glob('*.py'))+[ROOT/'pyproject.toml',Path(__file__),ROOT/'scripts/windows_sandbox.py',ROOT/'scripts/windows_sandbox_guest.py',ROOT/'scripts/check_setup_design.py',ROOT/'docs/design/setup-direction.json',ROOT/'docs/design/SETUP_DESIGN_DIRECTION.md']
    raster_suffixes={'.png','.jpg','.jpeg','.webp','.gif','.bmp','.ico'}
    paths += [path for path in (ROOT/'src').rglob('*') if path.is_file() and path.suffix.lower() in raster_suffixes]
    digest=hashlib.sha256()
    for path in sorted(paths):
        content=path.read_bytes()
        if path.suffix.lower() not in raster_suffixes:content=content.replace(b'\r\n',b'\n')
        digest.update(path.relative_to(ROOT).as_posix().encode());digest.update(content)
    return digest.hexdigest()


def junit_counts(xml):
    suites=ET.parse(xml).getroot().findall('testsuite')
    counts={key:sum(int(s.get(key,0)) for s in suites) for key in ('tests','failures','errors','skipped')}
    return counts['tests']-counts['failures']-counts['errors']-counts['skipped'],counts['skipped'],counts['failures']+counts['errors']


def sandbox_windows_pass(target,outcome):
    '''Run the real-window pass inside Windows Sandbox so no window reaches the host desktop.'''
    import windows_sandbox
    work='C:\\work'
    env={'QT_QPA_PLATFORM':'windows','PYTHONDONTWRITEBYTECODE':'1','LOCALAPPDATA':work+'\\runtime','USERPROFILE':work+'\\profile',
         'OPENMENU_V2_CAPTURE_DIR':work+'\\build\\v2-validation\\visual-windows-system'}
    args=['-m','pytest',*VISIBLE_TESTS,'-q','--disable-warnings',f'--junitxml={work}\\build\\v2-validation\\tests-windows-system.xml',f'--basetemp={work}\\tmp-windows-system']
    try:
        outcome['summary']=windows_sandbox.run_python_job(target/'sandbox',ROOT,SANDBOX_ENTRIES,args,env,
            collect=['build/v2-validation/visual-windows-system','build/v2-validation/tests-windows-system.xml'],timeout=3600,progress=lambda text:print('[sandbox]',text,flush=True))
    except Exception as error:
        outcome['error']=f'{type(error).__name__}: {error}'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check-docs',action='store_true')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--sandbox',dest='sandbox',action='store_const',const='on',help='run the real-window pass in Windows Sandbox (default when available)')
    mode.add_argument('--no-sandbox',dest='sandbox',action='store_const',const='off',help='run the real-window pass on this desktop')
    parser.set_defaults(sandbox='auto');args=parser.parse_args()
    from check_setup_design import refresh as refresh_design
    digest=source_digest()
    if args.check_docs:
        evidence=DOC.read_text(encoding='utf-8') if DOC.is_file() else ''
        if f'`{digest}`' not in evidence or 'Result: **PASS**' not in evidence:
            print('V2 evidence is stale. Run python scripts/validate_v2.py.');return 1
        if not refresh_design(ROOT,digest,check=True):
            print('Setup design documentation is stale. Run python scripts/validate_v2.py.');return 1
        print('V2 documentation matches source; setup design status is reported separately.');return 0
    use_sandbox=False
    if sys.platform=='win32' and args.sandbox!='off':
        import windows_sandbox
        use_sandbox=windows_sandbox.available()
        if args.sandbox=='on' and not use_sandbox:print('Windows Sandbox is not available; use --no-sandbox.');return 1
        if not use_sandbox:print('Windows Sandbox is not available; the real-window pass will open windows on this desktop.')
        elif windows_sandbox.running_processes():print('A Windows Sandbox is already running; close it or use --no-sandbox.');return 1
    target=ROOT/'build/v2-validation';target.mkdir(parents=True,exist_ok=True)
    DOC.write_text(f'# V2 generated validation\n\nSource digest: `{digest}`\n\nResult: **RUNNING**\n',encoding='utf-8')
    refresh_design(ROOT,digest)
    rows=[];success=True;notes=[]
    runs=[('offscreen',scale) for scale in ('1','1.25','1.5')]
    sandbox_outcome={};sandbox_thread=None
    if use_sandbox:
        sandbox_thread=threading.Thread(target=sandbox_windows_pass,args=(target,sandbox_outcome));sandbox_thread.start()
    elif sys.platform=='win32':runs.append(('windows','system'))
    for platform,scale in runs:
        environment=dict(os.environ,QT_QPA_PLATFORM='offscreen',QT_SCALE_FACTOR=scale,LOCALAPPDATA=str(target/'runtime'),USERPROFILE=str(target/'profile'))
        environment['QT_QPA_PLATFORM']=platform
        environment['OPENMENU_V2_CAPTURE_DIR']=str(target/f'visual-{platform}-{scale}')
        if scale=='system':environment.pop('QT_SCALE_FACTOR',None)
        for name in ('OPENMENU_GDEMU_MANAGER_HOME','OPENMENU_GDEMU_MANAGER_DOCUMENTS'):environment.pop(name,None)
        xml=target/f'tests-{platform}-{scale}.xml'
        xml.unlink(missing_ok=True)
        tests=[] if platform=='offscreen' and scale=='1' else VISIBLE_TESTS
        run=subprocess.run([sys.executable,'-m','pytest',*tests,'-q','--disable-warnings',f'--junitxml={xml}',f'--basetemp={target / ("tmp-"+platform+"-"+scale)}'],cwd=ROOT,env=environment)
        if not xml.exists():
            if sandbox_thread:sandbox_thread.join()
            return run.returncode or 1
        passed,skipped,failed=junit_counts(xml)
        display=scale
        if platform=='windows':
            probe=subprocess.run([sys.executable,'-c',"from PySide6.QtWidgets import QApplication; a=QApplication([]); print(a.primaryScreen().devicePixelRatio())"],env=environment,capture_output=True,text=True)
            display='system DPR '+probe.stdout.strip() if probe.returncode==0 else 'system'
        rows.append(f"| {platform} | {display} | {'Full suite' if not tests else 'V2 UI flows'} | {passed} | {skipped} | {failed} |")
        success=success and run.returncode==0
    if sandbox_thread:
        print('[sandbox] waiting for the real-window pass in Windows Sandbox...',flush=True)
        sandbox_thread.join()
        summary=sandbox_outcome.get('summary',{});result=summary.get('result',{})
        log=target/'sandbox/out/command.log'
        if log.is_file():print(''.join(log.read_text(encoding='utf-8',errors='replace').splitlines(keepends=True)[-15:]))
        collected=target/'sandbox/out/visual-windows-system';xml=target/'sandbox/out/tests-windows-system.xml'
        if 'error' in sandbox_outcome or 'error' in result or not xml.is_file():
            print('[sandbox] real-window pass failed:',sandbox_outcome.get('error') or result.get('error') or 'no JUnit report');return 1
        final=target/'visual-windows-system'
        if final.exists():shutil.rmtree(final)
        if collected.is_dir():shutil.move(str(collected),str(final))
        shutil.copy2(xml,target/'tests-windows-system.xml')
        passed,skipped,failed=junit_counts(target/'tests-windows-system.xml')
        probe=result.get('probe',{});screen=probe.get('available')
        rows.append(f"| windows | Windows Sandbox, system DPR {probe.get('dpr','?')} | V2 UI flows | {passed} | {skipped} | {failed} |")
        success=success and result.get('returncode')==0
        print(f"[sandbox] {summary.get('elapsed_seconds')} s; Sandbox in the foreground {summary.get('sandbox_foreground_seconds')} s over {summary.get('sandbox_foreground_events')} event(s); closed={summary.get('closed')}",flush=True)
        notes=['',f"The real Windows Qt pass ran inside Windows Sandbox with the host DPI. Its desktop offered {screen[0]}x{screen[1]} logical pixels (Windows Sandbox sizes it from the host monitor), so window-fit checks may run against a smaller screen than the host's. `--no-sandbox` runs this pass on the local desktop." if screen else 'The real Windows Qt pass ran inside Windows Sandbox with the host DPI.']
    lines=['# V2 generated validation','','Generated by `python scripts/validate_v2.py`. Do not edit results manually.','',f"UTC: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",'',f'Source digest: `{digest}`','',f"Result: **{'PASS' if success else 'FAIL'}**",'', '| Qt backend | Scale | Scope | Passed | Skipped | Failed |','| --- | --- | --- | ---: | ---: | ---: |',*rows,*notes,'',
        'These checks use generated covers and synthetic discs. They do not contact online providers or write to a real SD. Network tests are skipped in this offline suite; current opt-in provider evidence is recorded separately in docs/V2_PROVIDER_VALIDATION.md.',
        '', 'Design coverage: illustrated native preparation/backup (actual copy/failure/retry, persistent outcomes, scoped skip preference and required backup; choose/empty/blocked/read-only/ready/installed and expanded details, read-only GDEMU.ini findings in both languages, bounded rendering and stale-destination invalidation); backup; upgrade; save review with all five counts; providers and credentials; first-run language; About; bulk progress; standard messages and template inputs. Every exported original dialog has an explicit adapted/replaced disposition. Scrollable provider cells and fixed footers have separate reachability checks.',
        '', 'Rendered screenshots are generated in `build/v2-validation/visual-<backend>-<scale>/`. Automated reachability and snapshots do not substitute for human visual review; its findings and scope are recorded in `docs/V2_DIALOG_DESIGN_AUDIT.md`.',
        '', 'Setup art direction has a separate design gate in `docs/SETUP_DESIGN_VALIDATION.md`; a functional PASS in this report does not approve that new composition. Run `python scripts/check_setup_design.py --require-approval` before claiming it visually complete.',
        '', 'Portable startup is checked separately with `OpenMenuGDEMUManager.exe --self-test report.json`. It must report v2 startup/icons with no errors and without SD scanning or network requests. `OpenMenuGDEMUManager.exe --flow-test <empty folder>` then runs setup, GDI/CDI import, save and the menu/DAT/GDEMU.ini checks on generated discs; the Release build GitHub workflow runs both on the executable from the final ZIP.',
        '', '**Release gates still pending:** clean Windows VM; private/credentialed provider checks; real-world unsupported CDI layouts/deeper image checks; Dreamcast/GDEMU launch of imported GDI/CDI games. Existing v1 hardware reports do not certify this v2 build.','']
    DOC.write_text('\n'.join(lines),encoding='utf-8')
    return 0 if success else 1


if __name__=='__main__':raise SystemExit(main())
