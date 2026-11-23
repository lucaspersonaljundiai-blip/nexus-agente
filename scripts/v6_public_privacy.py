"""Fixed static privacy page, default OFF. No provider/database/secret access."""
from pathlib import Path

PATH='/privacidade'
SERVICE='srv-dbt3p661egvs73fb8q7g'
HOST='nexus-v6-standby-teste.onrender.com'
FILE=Path(__file__).resolve().parents[1]/'docs/privacy/privacidade-v6.html'


def privacy_response(env,request,start):
    if (env.get('NEXUS_V6_PUBLIC_PRIVACY_APPROVED')!='YES'
            or env.get('RENDER_SERVICE_ID')!=SERVICE
            or request.get('HTTP_HOST')!=HOST or request.get('wsgi.url_scheme')!='https'):
        start('404 Not Found',[('Content-Type','text/plain; charset=utf-8')]);return [b'NOT_FOUND']
    method=request.get('REQUEST_METHOD')
    if method not in ('GET','HEAD'):
        start('405 Method Not Allowed',[('Content-Type','text/plain; charset=utf-8'),('Allow','GET, HEAD')]);return [b'METHOD_DENIED']
    try:
        with FILE.open('rb') as stream:body=stream.read(65537)
        text=body.decode('utf-8')
        if (len(body)>65536 or not text.startswith('<!doctype html>')
                or '[ANTES DE PUBLICAR' in text or '[NOME COMPLETO' in text
                or '[E-MAIL' in text or 'Rascunho' in text):raise ValueError()
    except Exception:
        start('503 Service Unavailable',[('Content-Type','text/plain; charset=utf-8')]);return [b'PRIVACY_UNAVAILABLE']
    start('200 OK',[
        ('Content-Type','text/html; charset=utf-8'),('Content-Length',str(len(body))),
        ('Cache-Control','no-store'),('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),
        ('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")])
    return [] if method=='HEAD' else [body]
