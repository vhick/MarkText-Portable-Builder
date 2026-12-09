"""Stable source discovery and complete MarkText portable package assembly."""
import argparse
import hashlib
import json
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import urllib.request
import urllib.error
import urllib.parse
import zipfile

UPSTREAM = 'marktext/marktext'
ENGINES = {'custom-nsis': ['custom-nsis'], 'official': ['official'], 'both': ['custom-nsis', 'official']}

def version(value):
    m = re.fullmatch(r'v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', value)
    if not m or any(int(x)>65535 for x in m.groups()):
        raise ValueError('Expected stable numeric version X.Y.Z, each component <=65535')
    return '.'.join(m.groups())

def names(v, engine, rev):
    v = version(v)
    if engine not in ENGINES or not re.fullmatch(r'r[1-9]\d{0,5}', rev):
        raise ValueError('Invalid installer engine or revision')
    return (f'portable-v{v}-marktext-x64-{engine}-{rev}',
            f'MarkTextPortable-v{v}-win64.zip',
            [f'MarkTextPortable_{v}.0_{e}-{rev}.paf.exe' for e in ENGINES[engine]])

def api(path, missing=False):
    req = urllib.request.Request('https://api.github.com/'+path, headers={
        'Accept':'application/vnd.github+json','User-Agent':'MarkText-portable-builder',
        'Authorization':'Bearer '+os.environ['GH_TOKEN'], 'X-GitHub-Api-Version':'2022-11-28'})
    try:
        with urllib.request.urlopen(req, timeout=45) as r: return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404 and missing: return None
        raise

def release_version(release):
    if release.get('draft') or release.get('prerelease'): raise ValueError('Only stable public releases are allowed')
    return version(release['tag_name'])

def resolve_commit(tag):
    obj = api(f'repos/{UPSTREAM}/git/ref/tags/{urllib.parse.quote(tag,safe="")}')['object']
    for _ in range(8):
        if not re.fullmatch(r'[0-9a-f]{40}',obj['sha']): raise ValueError('Invalid source object SHA')
        if obj['type']=='commit': return obj['sha']
        if obj['type']!='tag': break
        obj=api(f'repos/{UPSTREAM}/git/tags/{obj["sha"]}')['object']
    raise ValueError('Could not resolve upstream tag to commit')

def release_state(existing, tag_ref, expected):
    if existing is None: return 'conflict' if tag_ref else 'new'
    if existing.get('draft') or existing.get('prerelease'): return 'conflict'
    assets = {a['name'] for a in existing.get('assets',[]) if a.get('state')=='uploaded' and a.get('size',0)>0}
    return 'complete' if set(expected) == assets and '<!-- portable-release-publisher:managed:v2 -->' in (existing.get('body') or '') else 'conflict'

def output(**fields):
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:
        for k,v in fields.items():
            if '\n' in str(v) or '\r' in str(v): raise ValueError('Invalid action output')
            f.write(f'{k}={v}\n')

def discover():
    requested=os.environ.get('REQUEST_VERSION','latest').strip()
    engine=os.environ.get('REQUEST_ENGINE') or 'custom-nsis'
    rev=os.environ.get('REQUEST_REVISION') or 'r2'
    scheduled=os.environ.get('GITHUB_EVENT_NAME')=='schedule'
    publish=os.environ.get('REQUEST_PUBLISH')=='true'
    endpoint='latest' if requested in ('','latest') else 'tags/v'+version(requested)
    rel=api(f'repos/{UPSTREAM}/releases/{endpoint}')
    v=release_version(rel)
    if requested not in ('','latest') and version(requested)!=v: raise ValueError('Release version mismatch')
    commit=resolve_commit(rel['tag_name'])
    tag, z, installers=names(v,engine,rev)
    repo=os.environ['GITHUB_REPOSITORY']
    existing=api(f'repos/{repo}/releases/tags/{tag}',True)
    ref=api(f'repos/{repo}/git/ref/tags/{tag}',True)
    state=release_state(existing,ref,[z,*installers,'SHA256SUMS.txt'])
    if publish and state=='conflict': raise ValueError(f'Conflicting existing tag/release {tag}; choose a new revision')
    build=not(scheduled and not publish) and not(publish and state=='complete')
    output(version=v,commit=commit,upstream_tag=rel['tag_name'],tag=tag,engine=engine,revision=rev,publish=str(publish).lower(),build=str(build).lower())
    print(f'Stable {v} ({commit}); release={tag}; existing={state}; build={build}; publish={publish}')
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as f: f.write(f'## MarkText {v}\nCommit: `{commit}`\n\nRelease: `{tag}`\n\nExisting: {state}; build: {build}; publish: {publish}\n')

def toolchain(root,v):
    manifest=json.loads((root/'package.json').read_text(encoding='utf-8'))
    desktop=json.loads((root/'packages/desktop/package.json').read_text(encoding='utf-8'))
    if manifest['version']!=v or desktop['version']!=v: raise ValueError('Manifest version does not match release')
    pm=re.fullmatch(r'pnpm@(\d+\.\d+\.\d+)(?:\+sha(?:224|512)\.[0-9a-f]+)?',manifest['packageManager'])
    if not pm: raise ValueError('Unrecognized upstream package manager')
    # Use the Node version from the upstream release workflow, not an arbitrary latest version.
    workflow=(root/'.github/workflows/release.yml').read_text(encoding='utf-8')
    nodes=set(re.findall(r'''(?m)^\s*node-version:\s*['"]?(\d+\.\d+\.\d+)['"]?\s*$''',workflow))
    if len(nodes)!=1: raise ValueError('Could not identify a unique upstream release Node version')
    if 'build:win:x64' not in manifest['scripts'] or 'build:win:x64' not in desktop['scripts']: raise ValueError('Upstream build command changed')
    if not (root/'pnpm-lock.yaml').is_file(): raise ValueError('Missing upstream pnpm lockfile')
    if not (root/'scripts/postinstall.ts').is_file(): raise ValueError('Missing upstream postinstall')
    return next(iter(nodes)),pm[1],manifest['engines']['node'],manifest['devDependencies']['electron']

def prepare(root,v,commit):
    if subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()!=commit: raise ValueError('Wrong upstream checkout')
    node,pnpm,node_range,electron=toolchain(root,v)
    output(node=node,pnpm=pnpm,node_range=node_range,electron=electron)
    print(f'Node {node}, pnpm {pnpm}, Electron {electron}, Node requirement {node_range}')

def safe_extract(z,dest):
    seen=set()
    with zipfile.ZipFile(z) as arc:
        for i in arc.infolist():
            p=PurePosixPath(i.filename)
            if not p.parts or p.is_absolute() or '..' in p.parts or '\\' in i.filename or any(':' in x or x.endswith((' ','.')) for x in p.parts) or stat.S_ISLNK(i.external_attr>>16): raise ValueError(f'Unsafe ZIP member: {i.filename}')
            key=str(p).casefold()
            if key in seen: raise ValueError('Duplicate ZIP path: '+i.filename)
            seen.add(key)
        arc.extractall(dest)

def pe_machine(p):
    with p.open('rb') as f:
        if f.read(2)!=b'MZ': raise ValueError('Invalid MZ: '+str(p))
        f.seek(60); offset=struct.unpack('<I',f.read(4))[0]
        f.seek(offset)
        if f.read(4)!=b'PE\0\0': raise ValueError('Invalid PE: '+str(p))
        return struct.unpack('<H',f.read(2))[0]

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def assemble(root, binary_zip, stage, v, commit, revision):
    if stage.exists(): raise ValueError('Refusing stale staging directory')
    temp=stage.parent/'extracted'
    if temp.exists(): raise ValueError('Refusing stale extraction')
    safe_extract(binary_zip,temp)
    app=temp/'App-Binary'
    if not (app/'marktext.exe').is_file() or not (app/'resources/app.asar').is_file(): raise ValueError('Missing application executable or ASAR')
    if (app/'marktext-user-data').exists(): raise ValueError('Private/replaceable profile in App-Binary')
    if pe_machine(app/'marktext.exe')!=0x8664: raise ValueError('MarkText is not x64')
    shutil.copytree(app,stage/'App/MarkText')
    info=stage/'App/AppInfo'; info.mkdir()
    other=stage/'Other'; other.mkdir()
    (stage/'Data/marktext-user-data').mkdir(parents=True)
    icon=root/'packages/desktop/static/icon.ico'
    if not icon.is_file() or icon.read_bytes()[:4]!=b'\x00\x00\x01\x00': raise ValueError('Upstream application icon missing or invalid')
    shutil.copy2(icon,info/'appicon.ico')
    (info/'appinfo.ini').write_text(f'''[Format]\nType=PortableApps.comFormat\nVersion=3.8\n\n[Details]\nName=MarkText Portable\nAppID=MarkTextPortable\nPublisher=MarkText Contributors & Community Portable Builder\nHomepage=https://github.com/vhick/MarkText-Portable-Builder\nCategory=Office\nDescription=Markdown editor\nLanguage=Multilingual\n\n[License]\nShareable=true\nOpenSource=true\nFreeware=true\nCommercialUse=true\n\n[Version]\nPackageVersion={v}.0\nDisplayVersion={v}\n\n[Control]\nIcons=1\nStart=MarkTextPortable.exe\n''',encoding='ascii')
    (info/'installer.ini').write_text('[CheckRunning]\nCloseEXE=marktext.exe\n',encoding='ascii')
    here=Path(__file__).resolve().parent
    for dest in (stage/'help.html',other/'help.html'): shutil.copy2(here/'marktext-help.html',dest)
    shutil.copy2(root/'LICENSE',other/'MARKTEXT-LICENSE.txt')
    shutil.copy2(root/'pnpm-lock.yaml',other/'pnpm-lock.yaml')
    shutil.copy2(here/'MarkTextPortable.cpp',other/'MarkTextPortable.cpp')
    node,pnpm,_,electron=toolchain(root,v)
    meta={'source_repo':UPSTREAM,'source_commit':commit,'version':v,'revision':revision,'node':node,'pnpm':pnpm,'electron_declared':electron,'electron_resolved':json.loads((root/'packages/desktop/node_modules/electron/package.json').read_text(encoding='utf-8'))['version'],'lockfile_sha256':digest(root/'pnpm-lock.yaml'),'compiled_app_sha256':digest(app/'marktext.exe'),'builder_commit':os.environ.get('GITHUB_SHA',''), 'profile':'Data/marktext-user-data','native_crash_reporter':'disabled by existing patches'}
    (other/'UPSTREAM.json').write_text(json.dumps(meta,indent=2)+'\n',encoding='utf-8')
    report=Path('build-report')
    if report.is_dir(): shutil.copytree(report,other/'BuildReport')
    with (other/'PORTABILITY.patch').open('wb') as f: subprocess.run(['git','-C',str(root),'diff','--','packages/desktop/src/main'],stdout=f,check=True)

def zip_stage(stage,target):
    if not (stage/'MarkTextPortable.exe').is_file() or pe_machine(stage/'MarkTextPortable.exe')!=0x8664: raise ValueError('Missing or invalid x64 launcher')
    if any(p.is_file() for p in (stage/'Data').rglob('*')): raise ValueError('Refusing to publish private Data')
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for p in sorted(stage.rglob('*')):
            if p.is_symlink(): raise ValueError('Unexpected symbolic link')
            z.write(p,p.relative_to(stage.parent).as_posix())
    with zipfile.ZipFile(target) as z:
        if z.testzip(): raise ValueError('ZIP integrity failure')

def compiler_paths(source, dest, relative, engine):
    """Conservative legacy Win32 path estimates for shared action v1.1.1."""
    if engine not in ENGINES:
        raise ValueError('Invalid installer engine')
    relative = str(relative).replace('/', '\\')
    paths = []
    if 'custom-nsis' in ENGINES[engine]:
        paths.append(ntpath.join(str(source), relative))
    if 'official' in ENGINES[engine]:
        isolated = ntpath.join(str(dest), '_upb_work', 'official', 'isolated-source', ntpath.basename(str(source)))
        paths.append(ntpath.join(isolated, relative))
        # Official NSIS starts in Other\\Source and uses ..\\..\\App etc.
        paths.append(ntpath.join(isolated, 'Other', 'Source', '..', '..', relative))
    return [p.replace('/', '\\') for p in paths]


def path_units(value):
    # MAX_PATH includes the terminating NUL; Windows counts UTF-16 code units.
    return len(value.encode('utf-16-le')) // 2


def preflight_paths(stage, short_source, short_output, engine):
    longest = (0, '')
    for item in stage.rglob('*'):
        if item.is_symlink() or (hasattr(item, 'is_junction') and item.is_junction()):
            raise ValueError('Unexpected link in staging: ' + str(item))
        rel = item.relative_to(stage).as_posix()
        if rel.split('/')[0].casefold() == 'data':
            if item.is_file():
                raise ValueError('Refusing to stage private Data')
            continue  # Data is deliberately excluded by the shared installer.
        for path in compiler_paths(short_source, short_output, rel, engine):
            count = path_units(path)
            longest = max(longest, (count, path))
            if count >= 260:
                raise ValueError(f'NSIS_PATH_BUDGET: {count} UTF-16 units (maximum 259 before NUL): {path}. Review native build outputs or shorten the packaging root; no files were removed.')
    return longest


def short_stage(stage, engine, base=None):
    """Use a fresh shallow real directory, not a mapped drive or symlink."""
    if stage.name != 'MarkTextPortable' or not (stage/'MarkTextPortable.exe').is_file():
        raise ValueError('Expected complete MarkTextPortable staging directory')
    if engine not in ENGINES:
        raise ValueError('Invalid installer engine')
    # Hosted Windows runner: its temp drive root is normally D:\\.
    # Fall back to RUNNER_TEMP if the root is not writable; still enforce budget.
    if base is None:
        runner_temp = Path(os.environ['RUNNER_TEMP']).resolve()
        candidates = [Path(runner_temp.anchor), runner_temp]
    else:
        candidates = [Path(base)]
    errors = []
    for parent in candidates:
        try:
            work = Path(tempfile.mkdtemp(prefix='mt', dir=parent))
            break
        except OSError as exc:
            errors.append(str(exc))
    else:
        raise RuntimeError('Cannot create a short installer workspace: ' + '; '.join(errors))
    source = work / 'MarkTextPortable'
    dest = work / 'o'
    try:
        count, path = preflight_paths(stage, str(source), str(dest), engine)
        print(f'NSIS_PATH_BUDGET: longest projected path = {count}/259 UTF-16 units: {path}')
        shutil.copytree(stage, source)
        dest.mkdir()
        # Verify the short copy is byte-for-byte equal to the portable ZIP input.
        original = {x.relative_to(stage).as_posix(): digest(x) for x in stage.rglob('*') if x.is_file()}
        copied = {x.relative_to(source).as_posix(): digest(x) for x in source.rglob('*') if x.is_file()}
        if original != copied:
            raise ValueError('Short-path staging payload mismatch')
        print(f'Short packaging root: {work}; verified {len(original)} unchanged files')
        return source, dest
    except Exception:
        shutil.rmtree(work)
        raise


if __name__=='__main__':
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('discover')
    a=sub.add_parser('prepare'); a.add_argument('root',type=Path); a.add_argument('version'); a.add_argument('commit')
    a=sub.add_parser('assemble'); a.add_argument('root',type=Path); a.add_argument('binary_zip',type=Path); a.add_argument('stage',type=Path); a.add_argument('version'); a.add_argument('commit'); a.add_argument('revision')
    a=sub.add_parser('zip'); a.add_argument('stage',type=Path); a.add_argument('target',type=Path)
    a=sub.add_parser('short-stage'); a.add_argument('stage',type=Path); a.add_argument('engine',choices=ENGINES)
    args=p.parse_args()
    if args.command=='discover': discover()
    elif args.command=='prepare': prepare(args.root,version(args.version),args.commit)
    elif args.command=='assemble': assemble(args.root,args.binary_zip,args.stage,version(args.version),args.commit,args.revision)
    elif args.command=='short-stage':
        source,dest=short_stage(args.stage,args.engine)
        output(source=source,dest=dest)
    else: zip_stage(args.stage,args.target)
