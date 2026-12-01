#!/usr/bin/env python3
"""Move ordinary data directories between the home SSD and shared NTFS HDD."""
import argparse
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HOME = Path.home().resolve()
HDD = Path('/mnt/data')
UUID = os.environ.get('OFFLOAD_UUID', '')
FSTAB = Path('/etc/fstab')
MARK = '# offload-tool managed: '
PROTECTED = {'.git', '.ssh', '.gnupg', '.config', '.local', '.cache', '.mozilla', '.venv', 'venv', 'miniconda3', 'anaconda3', 'miniforge3', 'mambaforge', 'conda-meta', '.conda', '.docker', '.kube'}

class Problem(Exception): pass

def run(*args, capture=False):
    return subprocess.run([str(x) for x in args], check=True, text=True, stdout=subprocess.PIPE if capture else None).stdout

def sudo(*args): return run('sudo', *args)

def inside(p, root): return p == root or root in p.parents

def path_arg(s):
    p = Path(os.path.abspath(os.path.expanduser(s)))
    if not inside(p, HOME) or p == HOME or p.resolve() != p:
        raise Problem('Choose a real directory strictly inside your home (no symlink components).')
    if any(x.startswith('.') or x in PROTECTED for x in p.relative_to(HOME).parts):
        raise Problem('Hidden, configuration, Git and environment directories are protected.')
    if any(c in str(p) for c in '\n\r\t\\#'):
        raise Problem('Tabs, newlines, backslashes and # in paths are not supported.')
    return p

def dest(p): return HDD / p.relative_to(HOME)

def mounts():
    data = json.loads(run('findmnt','-J','-l','-o','TARGET,SOURCE,FSTYPE',capture=True))
    return {Path(x['target']): x for x in data['filesystems'] if x.get('target','').startswith('/')}

def hdd_ok():
    if not UUID: raise Problem('Set OFFLOAD_UUID to the UUID of your shared HDD in ~/.bashrc.')
    m = mounts().get(HDD)
    if not m: raise Problem('/mnt/data is not mounted. Stop; no files were moved.')
    dev = run('findmnt','-n','-o','SOURCE','--mountpoint',HDD,capture=True).strip().split('[')[0]
    expected = Path('/dev/disk/by-uuid') / UUID
    if not expected.exists() or Path(dev).resolve() != expected.resolve():
        raise Problem('Mounted HDD is not the expected NTFS volume.')
    if 'rw' not in run('findmnt','-n','-o','OPTIONS','--mountpoint',HDD,capture=True).strip().split(','):
        raise Problem('HDD is not writable.')

def exact_bind(p, d):
    if p not in mounts() or not d.is_dir(): return False
    try: return os.path.samefile(p,d)
    except OSError: return False

def esc(p): return str(p).replace(' ', r'\040')

def entry(p):
    return f'{esc(dest(p))} {esc(p)} none bind,nofail,x-systemd.requires-mounts-for=/mnt/data 0 0'

def managed(text=None):
    text = FSTAB.read_text() if text is None else text
    result = {}
    lines = text.splitlines()
    for i,line in enumerate(lines):
        if line.startswith(MARK):
            p = path_arg(line[len(MARK):])
            if i+1 >= len(lines) or lines[i+1] != entry(p):
                raise Problem(f'Unexpected managed fstab entry for {p}; inspect manually.')
            if p in result: raise Problem(f'Duplicate managed mount: {p}')
            result[p] = dest(p)
    return result

def set_fstab(old, new):
    if FSTAB.read_text() != old: raise Problem('fstab changed concurrently; retry after inspection.')
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    sudo('cp','-a',FSTAB,f'/etc/fstab.offload-{stamp}.bak')
    # Stage on the same filesystem, then atomically replace the file.
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
        f.write(new); tmp = f.name
    try:
        stage = '/etc/.fstab.offload-' + stamp
        sudo('install','-o','root','-g','root','-m','0644',tmp,stage)
        sudo('mv','-T',stage,FSTAB)
        sudo('systemctl','daemon-reload')
    finally: os.unlink(tmp)

def fstab_add(p):
    old = FSTAB.read_text()
    if p in managed(old): raise Problem('Already managed.')
    for line in old.splitlines():
        fields = line.split()
        if len(fields)>1 and not line.lstrip().startswith('#') and fields[1] == esc(p):
            raise Problem('A pre-existing fstab entry uses this target.')
    set_fstab(old, old.rstrip('\n')+'\n'+MARK+str(p)+'\n'+entry(p)+'\n')

def fstab_remove(p):
    old=FSTAB.read_text(); block=MARK+str(p)+'\n'+entry(p)+'\n'
    if block not in old: raise Problem('Managed entry not found.')
    set_fstab(old,old.replace(block,'',1))

def check_overlap(p, allow_self=False):
    for m in mounts():
        if inside(m,p) or (inside(p,m) and inside(m,HOME)):
            if allow_self and m == p: continue
            raise Problem(f'Overlapping mount: {m}')
    for m in managed():
        if inside(m,p) or inside(p,m):
            if allow_self and m == p: continue
            raise Problem(f'Overlapping managed directory: {m}')

def scan(p):
    total=0
    for root, dirs, files in os.walk(p, followlinks=False, onerror=lambda e: (_ for _ in ()).throw(e)):
        for name in dirs+files:
            q=Path(root)/name; s=q.lstat()
            if name in PROTECTED or name == 'pyvenv.cfg': raise Problem(f'Protected software/repository content: {q}')
            if not (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)):
                raise Problem(f'Symlink or special file not supported: {q}')
            if stat.S_ISREG(s.st_mode):
                if s.st_nlink>1 or s.st_mode & 0o111:
                    raise Problem(f'Hard-linked or executable file not supported on shared NTFS: {q}')
                total+=s.st_size
            if any(c in name for c in '<>:"\\|?*') or name.endswith((' ','.')) or re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',name,re.I):
                raise Problem(f'Windows-incompatible filename: {q}')
        if len({n.casefold() for n in dirs+files}) != len(dirs+files):
            raise Problem(f'Case-colliding filenames in {root}')
    return total

def check_dest(d):
    if d.exists() or d.is_symlink(): raise Problem(f'Destination already exists: {d}')
    if d.parent.resolve() != d.parent: raise Problem('HDD destination has a symlink component.')
    for m in mounts():
        if m != HDD and (inside(m,d) or (inside(d,m) and inside(m,HDD))):
            raise Problem(f'Overlapping HDD mount: {m}')

def free_check(p, n):
    if shutil.disk_usage(p).free < n: raise Problem(f'Insufficient free space at {p}.')

def verify_copy(a,b):
    changes=run('rsync','-rnc','--delete','--itemize-changes',str(a)+'/',str(b)+'/',capture=True)
    if changes.strip(): raise Problem('Checksum verification failed:\n'+changes[:2000])

def copy(a,b):
    run('rsync','-rt','--info=progress2',str(a)+'/',str(b)+'/')
    verify_copy(a,b)

def backup_name(p, tag):
    return p.with_name('.'+p.name+'.'+tag+'-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))

def ask(msg): return input(msg+' [y/N] ').strip().lower() in ('y','yes')

def offload(p,dry=False):
    hdd_ok(); check_overlap(p)
    if not p.is_dir(): raise Problem('Source directory does not exist.')
    d=dest(p); check_dest(d); n=scan(p); free_check(HDD,n)
    print(f'SSD: {p}\nHDD: {d}\nData: {n/1024**3:.3f} GiB')
    if dry: return
    if not ask('Stop all programs using this directory first. Proceed?'): return
    sudo('-v')
    d.parent.mkdir(parents=True,exist_ok=True); d.mkdir()
    copy(p,d)
    b=backup_name(p,'ssd-backup'); p.rename(b)
    try:
        verify_copy(b,d)
        # A root-owned, inaccessible placeholder blocks normal user writes if the mount fails.
        sudo('mkdir','-m','000',p)
        sudo('mount','--bind',d,p)
        if not exact_bind(p,d): raise Problem('Bind mount verification failed.')
        fstab_add(p)
    except BaseException:
        print(f'Offload interrupted. Original data is preserved at {b}; HDD copy at {d}. Do not delete either. Inspect mounts and fstab before recovery.',file=sys.stderr)
        raise
    print(f'Offloaded and registered: {p}\nOriginal SSD backup: {b}')
    if ask('Delete the verified original SSD backup to reclaim space?'):
        if not exact_bind(p,d): raise Problem('Mount changed; retaining backup.')
        verify_copy(b,d)
        # No nested mount may have appeared in the backup.
        if any(inside(m,b) for m in mounts()): raise Problem('Backup contains a mount; retaining it.')
        shutil.rmtree(b); print('SSD space released.')
    else: print('Backup retained; SSD space will not be reclaimed until it is removed.')

def restore(p,dry=False):
    hdd_ok(); d=managed().get(p)
    if d is None: raise Problem('Not managed by this utility.')
    if not exact_bind(p,d): raise Problem('Expected bind mount is not active.')
    check_overlap(p,True); n=scan(d); free_check(p.parent,n)
    print(f'HDD: {d}\nSSD: {p}\nData: {n/1024**3:.3f} GiB')
    if dry: return
    if not ask('Stop all programs using this directory first. Restore?'): return
    sudo('-v')
    stage=backup_name(p,'restore-stage'); stage.mkdir()
    copy(d,stage)
    try:
        sudo('umount',p)
        verify_copy(d,stage)
        # Remove only the empty placeholder; never recursively remove a mount target.
        sudo('rmdir',p)
        stage.rename(p)
        fstab_remove(p)
    except BaseException:
        print(f'Restore interrupted. HDD original: {d}; SSD copy: {stage} (or {p} if already renamed). Inspect mounts and fstab before recovery.',file=sys.stderr)
        raise
    b=backup_name(d,'hdd-backup'); d.rename(b)
    print(f'Restored to SSD: {p}\nHDD backup retained: {b}')

def status(p):
    d=managed().get(p)
    if d:
        try: hdd_ok(); ok=exact_bind(p,d)
        except (Problem,subprocess.CalledProcessError): ok=False
        print(f'{"OK" if ok else "FAILED"}: {p} -> {d}'); return ok
    if not p.exists(): raise Problem('Directory does not exist.')
    print(run('findmnt','-T',p,'-o','TARGET,SOURCE,FSTYPE',capture=True).rstrip()); return True

def main():
    alias=Path(sys.argv[0]).name
    commands={'offload':'offload','restore':'restore','offload-status':'status','offload-list':'list','offload-verify':'verify'}
    parser=argparse.ArgumentParser(description=__doc__)
    if alias not in commands:
        parser.add_argument('action',choices=commands.values())
    parser.add_argument('folder',nargs='?'); parser.add_argument('--dry-run',action='store_true')
    a=parser.parse_args(); action=commands.get(alias) or a.action
    lockdir=HOME/'.local/state/offload-tool'; lockdir.mkdir(parents=True,exist_ok=True)
    with open(lockdir/'lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if action in ('list','verify'):
            if a.folder: parser.error('No folder expected')
            entries=managed()
            if not entries: print('No managed folders yet.')
            ok=True
            for p in entries: ok=status(p) and ok
            return 0 if ok else 1
        if not a.folder: parser.error('A folder is required')
        p=path_arg(a.folder)
        if action=='offload': offload(p,a.dry_run)
        elif action=='restore': restore(p,a.dry_run)
        else: return 0 if status(p) else 1
    return 0

if __name__=='__main__':
    try: sys.exit(main())
    except (Problem,OSError,subprocess.CalledProcessError) as e:
        print(f'Error: {e}',file=sys.stderr); sys.exit(1)
    except KeyboardInterrupt:
        print('\nInterrupted. Retained copies may need inspection.',file=sys.stderr); sys.exit(130)
