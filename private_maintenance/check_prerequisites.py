"""Offline dependency/syntax check only; never import supplied operational code."""
import ast,importlib.util,json,pathlib,signal
root=pathlib.Path(__file__).parent
syntax=[]
for path in (root/'supplied').glob('*.py'):
    ast.parse(path.read_text(encoding='utf-8'));syntax.append(path.name)
def available(name):
    try:return importlib.util.find_spec(name) is not None
    except (ModuleNotFoundError,ValueError):return False
result={'syntax_checked':sorted(syntax),
        'google_auth_available':available('google.oauth2._client'),
        'psycopg_available':available('psycopg'),
        'posix_timer_available':all(hasattr(signal,x) for x in ('getitimer','setitimer','ITIMER_REAL','SIGALRM')),
        'missing_supplied_dependencies':[x for x in ('migrate.py','provision_read_policy.py') if not (root/'supplied'/x).exists()],
        'read_renewal_implementation_supplied':True,
        'local_test_results':json.loads((root/'test-results-local.json').read_text(encoding='utf-8'))}
(root/'verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
