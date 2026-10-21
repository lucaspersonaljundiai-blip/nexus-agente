"""Deterministic test shard runner; independent unittest module processes. Local only."""
import sys
import unittest
from pathlib import Path
root=Path(__file__).parent
sys.path.insert(0,str(root/'tests'))
parts=5
if len(sys.argv)!=2 or not sys.argv[1].isdigit() or int(sys.argv[1])>=parts:
    raise SystemExit('Uso: python run_test_shard.py 0..4')
shard=int(sys.argv[1])
modules=sorted(p.stem for p in (root/'tests').glob('test*.py'))
assigned=modules[shard::parts]
loader=unittest.defaultTestLoader
suite=unittest.TestSuite(loader.loadTestsFromName(m) for m in assigned)
print(f'SHARD {shard}/{parts}: {len(assigned)} módulos, {suite.countTestCases()} testes',flush=True)
result=unittest.TextTestRunner(verbosity=0).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
