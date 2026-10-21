"""Standalone offline unittest sharder; no production services."""
import os
from pathlib import Path
import sys
import unittest

root=Path(__file__).resolve().parent
os.chdir(root)
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/'tests'))
loader=unittest.defaultTestLoader
suite=loader.discover(str(root/'tests'),pattern='test*.py',top_level_dir=str(root/'tests'))

def flatten(s):
    for v in s:
        if isinstance(v,unittest.TestSuite): yield from flatten(v)
        else: yield v

tests=list(flatten(suite))
if len(sys.argv)!=2 or sys.argv[1] not in ('0','1','2','3'):
    print(f'Shard required 0..3; discovered {len(tests)} tests')
    raise SystemExit(2)
index=int(sys.argv[1]);part=tests[index::4]
print(f'RUNNING SHARD {index} /4, {len(part)} of {len(tests)}',flush=True)
runner=unittest.TextTestRunner(verbosity=2 if os.environ.get("NEXUS_VERBOSE") else 0)
result=runner.run(unittest.TestSuite(part))
print(f'SHARD_DONE={index} CASES={result.testsRun} FAILS={len(result.failures)} ERRORS={len(result.errors)}')
raise SystemExit(0 if result.wasSuccessful() else 1)