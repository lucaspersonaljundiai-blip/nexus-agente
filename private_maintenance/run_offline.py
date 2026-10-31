"""Only tests; no operational entrypoints. --linux-full requires real SDK/POSIX."""
import argparse,hashlib,importlib,io,json,pathlib,sys,unittest
root=pathlib.Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--repo',type=pathlib.Path,
    default=root.parent/'nexus-review'/'nexus_integrado');p.add_argument('--linux-full',action='store_true')
args=p.parse_args()
for path in (root,root/'supplied',args.repo,args.repo/'tests'):
    sys.path.insert(0,str(path))
blocked={
 'test_deadline_armed_and_restored':'POSIX timer API unavailable on Windows',
 'test_transport_one_post_no_proxy_redirect_retry':'POSIX timer API unavailable on Windows',
 'test_strict_transport_json_and_limits':'POSIX timer API unavailable on Windows',
 'test_official_sdk_rotation_or_omission':'official google-auth unavailable locally',
 'test_scope_expansion_and_bad_expiry_denied':'official google-auth unavailable locally'}
suite=unittest.TestSuite()
for name in ('test_maintenance','test_adapters','test_read_renewal','test_transaction_guard','test_supervised'):
    suite.addTests(unittest.defaultTestLoader.loadTestsFromName(name))
original=importlib.import_module('test_write_renewal')
for name in unittest.defaultTestLoader.getTestCaseNames(original.Tests):
    if args.linux_full or name not in blocked:suite.addTest(original.Tests(name))
if args.linux_full:
    suite.addTests(unittest.defaultTestLoader.loadTestsFromName('test_sdk_linux'))
log=io.StringIO();result=unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
print(log.getvalue())
report={'run':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),
        'skipped':len(result.skipped),'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
        'blocked_not_run':{} if args.linux_full else blocked|{'test_sdk_linux':'official google-auth unavailable locally'},
        'mode':'linux-full' if args.linux_full else 'local-offline'}
suffix='linux' if args.linux_full else 'local'
(root/f'test-results-{suffix}.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
(root/f'test-results-{suffix}.txt').write_text(log.getvalue(),encoding='utf-8')
print(json.dumps(report))
sys.exit(not result.wasSuccessful())
