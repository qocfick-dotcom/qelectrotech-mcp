"""Create, inspect and export QET projects in a configurable workspace."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
CONFIG=Path(os.environ.get('QET_ENVIRONMENT_FILE', str(Path(__file__).with_name('environment.json'))))


def read_config():
    if not CONFIG.is_file():
        raise FileNotFoundError('Copy _tools/environment.example.json to _tools/environment.json and configure local paths')
    cfg=json.loads(CONFIG.read_text(encoding='utf-8-sig'))
    for key in ['workspace_root','qet_repo','qet_binary','qet_export_binary','elements_dir','font_dir','pdftoppm','python','titleblock']:
        if key in cfg:
            value=os.path.expandvars(os.path.expanduser(cfg[key]))
            cfg[key]=str((ROOT/value).resolve()) if not Path(value).is_absolute() else value
    return cfg
def write_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')


def doctor():
    cfg=read_config();checks={}
    for key in ['qet_repo','qet_binary','qet_export_binary','elements_dir','font_dir','pdftoppm','python']:
        checks[key]={'path':cfg[key],'exists':Path(cfg[key]).exists()}
    modules={name:importlib.util.find_spec(name) is not None for name in ['fitz','PIL','xlrd','ezdxf','yaml']}
    ok=all(x['exists'] for x in checks.values()) and modules['fitz'] and modules['PIL']
    report={'ok':ok,'active_python':sys.executable,'configured_paths':checks,'modules':modules,'optional_modules':['xlrd','ezdxf','yaml'],'note':'Paths and imports checked; use a sample export to verify the actual QET binary.'}
    print(json.dumps(report,ensure_ascii=False,indent=2));return 0 if ok else 1


def init_project(code,title):
    if not code.strip() or code.startswith('_') or re.search(r'[<>:"/\\|?*\x00-\x1f]',code) or code in {'.','..'} or code[-1] in '. ':
        raise ValueError('Project code must be a single valid Windows folder name and may not start with _')
    if code.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
        raise ValueError('Reserved Windows folder name')
    target=(ROOT/code).resolve()
    if target.parent!=ROOT.resolve():raise ValueError('Project escaped workspace')
    if target.exists():raise FileExistsError(f'Project already exists; inspect its inputs instead of overwriting: {target}')
    shutil.copytree(ROOT/'_templates/project',target)
    data=json.loads((target/'project.json').read_text(encoding='utf-8'))
    # Git does not retain empty template directories.
    for folder in ['01_inputs','02_analysis','03_source','04_qet','05_exports','06_review','07_delivery']:
        (target/folder).mkdir(exist_ok=True)
    data.update(project_code=code,title=title or code,created_date=datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d'))
    write_json(target/'project.json',data)
    print(json.dumps({'project':str(target),'inputs':str(target/'01_inputs'),'next':'Place source documents in 01_inputs, then ask the agent to process this project.'},ensure_ascii=False))
    return 0


def inventory(project):
    project=Path(project).resolve();source=project/'01_inputs'
    if not source.is_dir():raise FileNotFoundError(source)
    rows=[]
    for p in sorted(source.rglob('*')):
        if not p.is_file() or p.name in {'README.md','.gitkeep'}:continue
        try:p.resolve().relative_to(source.resolve())
        except ValueError:raise ValueError(f'Input symlink escapes project: {p}')
        rows.append({'path':p.relative_to(project).as_posix(),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'suffix':p.suffix.lower()})
    data={'project':str(project),'files':rows,'count':len(rows),'generated_utc':datetime.now(timezone.utc).isoformat()}
    write_json(project/'02_analysis/source_inventory.json',data)
    print(json.dumps(data,ensure_ascii=False,indent=2));return 0


def run_process(argv,env,timeout=180):
    result=subprocess.run([str(x) for x in argv],env=env,capture_output=True,timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:
        raise RuntimeError(f'Process failed ({result.returncode}): {argv[0]}\n{result.stderr.decode("utf-8",errors="replace")}')
    return result


def assert_output_path(path):
    path=Path(path)
    if any(part.casefold()=='01_inputs' for variant in (path.absolute(),path.resolve()) for part in variant.parts):
        raise ValueError(f'Output may not modify original inputs: {path}')


def native_links_required(qet,explicit=False):
    for parent in Path(qet).resolve().parents:
        manifest=parent/'project.json'
        if manifest.is_file():
            data=json.loads(manifest.read_text(encoding='utf-8-sig'))
            required=data.get('requirements',{}).get('native_interruption_links',False)
            if not isinstance(required,bool):raise ValueError('native_interruption_links must be a JSON boolean')
            return explicit or required
    return explicit


def export_project(qet,pdf,review,no_a3=False,require_native_links=False):
    import fitz
    from pdf_a3_keep_links import resize_pdf
    assert_output_path(pdf)
    if review:assert_output_path(review)
    qet=Path(qet).resolve();pdf=Path(pdf).resolve()
    if not qet.is_file():raise FileNotFoundError(qet)
    if qet==pdf:raise ValueError('PDF output cannot overwrite QET input')
    if qet.suffix.lower()!='.qet' or pdf.suffix.lower()!='.pdf':raise ValueError('Expected .qet input and .pdf output')
    require_native_links=native_links_required(qet,require_native_links)
    cfg=read_config()
    if review:review=Path(review).resolve()
    else:
        project=qet.parent.parent if qet.parent.name=='04_qet' else pdf.parent
        review=project/'06_review'
    assert_output_path(review)
    review.mkdir(parents=True,exist_ok=True);pdf.parent.mkdir(parents=True,exist_ok=True)
    base=review/f'{pdf.stem}_export';base.mkdir(exist_ok=True)
    cli_env=dict(os.environ,QT_QPA_PLATFORM='offscreen',QT_QPA_FONTDIR=cfg['font_dir'],QET_ELEMENTS_DIR=cfg['elements_dir'])
    export_env=dict(cli_env);export_env.pop('QT_QPA_PLATFORM',None)
    # Native export is sensitive to Unicode paths. All native file arguments
    # are ASCII staging paths; the requested project remains untouched.
    stage_root=ROOT/'_tools/_staging';stage_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='export_',dir=stage_root) as temp:
        stage=Path(temp);source=stage/'project.qet';raw=stage/'raw.pdf';final=stage/'final.pdf'
        shutil.copyfile(qet,source)
        source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        shutil.copyfile(source,base/'source.qet')
        for flag,name in [('--cli-validate','qet_validate.json'),('--cli-netlist','qet_netlist.json')]:
            result=run_process([cfg['qet_binary'],flag,source],cli_env)
            (base/name).write_bytes(result.stdout)
            parsed=json.loads(result.stdout.decode('utf-8-sig'))
            if not parsed.get('ok'):raise RuntimeError(f'{flag} reported failure; inspect {base/name}')
        result=run_process([cfg['qet_export_binary'],'--export-pdf',source,raw],export_env)
        (base/'export.log').write_bytes(result.stdout+result.stderr)
        if not raw.is_file():raise RuntimeError('QET exited without producing a PDF; inspect export.log and QT_QPA_PLATFORM')
        with fitz.open(raw) as d:
            raw_pages=len(d);raw_links=sum(len(p.get_links()) for p in d)
        if no_a3:
            shutil.copyfile(raw,final);resize={'pages':raw_pages,'input_links':raw_links,'output_links':raw_links,'resized':False}
        else:resize=resize_pdf(raw,final)
        # Audit before replacing the user's requested exported PDF.
        audit_args=[sys.executable,ROOT/'_tools/audit_links.py',source,'--pdf',final,'--output',base/'links.json']
        if require_native_links:audit_args.append('--require-native-links')
        audit=run_process(audit_args,export_env)
        (base/'link_audit.log').write_bytes(audit.stdout+audit.stderr)
        if hashlib.sha256(qet.read_bytes()).hexdigest()!=source_hash:
            raise RuntimeError('QET source changed during export; requested PDF was not replaced. Re-run using the saved project.')
        shutil.copyfile(raw,base/'raw.pdf')
        shutil.copyfile(final,pdf)
        audit_data=json.loads((base/'links.json').read_text(encoding='utf-8'))
        audit_data['qet_path']=str(qet)
        audit_data['qet_sha256']=source_hash
        audit_data['export_snapshot']=str(base/'source.qet')
        audit_data['pdf_path']=str(pdf)
        audit_data['pdf_sha256']=hashlib.sha256(pdf.read_bytes()).hexdigest()
        write_json(base/'links.json',audit_data)
    if 'output' in resize:resize['output']=str(pdf)
    report={'source_qet':str(qet),'source_sha256':source_hash,'export_snapshot':str(base/'source.qet'),'final_pdf':str(pdf),'final_sha256':hashlib.sha256(pdf.read_bytes()).hexdigest(),'pages':raw_pages,'native_pdf_links':raw_links,'require_native_links':require_native_links,'a3_conversion':resize,'review_dir':str(base),'visual_review':'not_run; render and inspect each page before delivery'}
    write_json(base/'export_summary.json',report)
    print(json.dumps(report,ensure_ascii=False,indent=2));return 0


def main():
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('doctor')
    p=commands.add_parser('init');p.add_argument('code');p.add_argument('--title',default='')
    p=commands.add_parser('inventory');p.add_argument('project',type=Path)
    p=commands.add_parser('export');p.add_argument('qet',type=Path);p.add_argument('--pdf',type=Path,required=True);p.add_argument('--review',type=Path);p.add_argument('--no-a3',action='store_true');p.add_argument('--require-native-links',action='store_true')
    args=parser.parse_args()
    try:
        if args.command=='doctor':return doctor()
        if args.command=='init':return init_project(args.code,args.title)
        if args.command=='inventory':return inventory(args.project)
        return export_project(args.qet,args.pdf,args.review,args.no_a3,args.require_native_links)
    except Exception as error:
        print(f'{type(error).__name__}: {error}',file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(main())
