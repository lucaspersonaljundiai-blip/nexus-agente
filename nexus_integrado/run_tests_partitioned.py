"""Runs every historical test and every current test in small reproducible groups.

Small groups avoid an execution time limit in some temporary notebooks.
No tests are silently dropped; all test_*.py files are discovered dynamically.
"""
from pathlib import Path
import subprocess
import sys
import os
import re

ROOT = Path(__file__).resolve().parent
files = sorted((ROOT/'tests').glob('test*.py'))
if not files:
    raise SystemExit('No current test files found')
groups = [[x.stem for x in files[i:i+10]] for i in range(0,len(files),10)]
env = dict(os.environ)
env['PYTHONPATH']=os.pathsep.join([str(ROOT),str(ROOT/'tests'),env.get('PYTHONPATH','')])
results=[]
commands=[([sys.executable,'-m','unittest','discover','-s','.','-p','teste*.py','-q'],'historical')]
commands += [([sys.executable,'-m','unittest','-q',*group],f'current_{i}') for i,group in enumerate(groups,1)]
for command,name in commands:
    finished=subprocess.run(command,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    match=re.search(r'Ran (\d+) tests', finished.stdout)
    count=int(match.group(1)) if match else 0
    results.append((name,count,finished.returncode))
    print(f'{name}: {count} tests; exit={finished.returncode}',flush=True)
    if finished.returncode or not match or 'OK' not in finished.stdout:
        print(finished.stdout)
        raise SystemExit(1)
print('TOTAL:',sum(x[1] for x in results),'tests; all groups OK')
