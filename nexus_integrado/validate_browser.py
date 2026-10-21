"""Optional REAL Chromium visual smoke test, LOCAL and fictional only.
Requires playwright and system Chromium; not part of unit-test suite.
"""
import subprocess
import tempfile
import time
import socket
import http.client
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parent
OUT=Path(tempfile.gettempdir())/'nexus_interface_mobile_cascata.png'
PORT=8793
with tempfile.TemporaryDirectory() as directory:
    with tempfile.TemporaryFile(mode='w+t') as logfile:
        server=subprocess.Popen(['python','demo_agenda_duravel.py','--directory',directory,
                                 '--serve','--port',str(PORT)],cwd=ROOT,stdout=logfile,stderr=subprocess.STDOUT)
        try:
            for _ in range(80):
                if server.poll() is not None: raise RuntimeError('Server exited')
                try:
                    with socket.create_connection(('127.0.0.1',PORT),0.1): break
                except OSError: time.sleep(.1)
            else: raise RuntimeError('Server did not start')
            logfile.flush(); logfile.seek(0)
            text=logfile.read()
            creds_line=next(line for line in text.splitlines() if 'Credencial temporária' in line)
            secret=creds_line.split(':',1)[1].strip()
            with sync_playwright() as pw:
                browser=pw.chromium.launch(headless=True, executable_path='/usr/bin/chromium',args=['--no-sandbox'])
                page=browser.new_page(viewport={'width':390,'height':844},device_scale_factor=1)
                # Chromium in this sandbox blocks direct localhost navigation.
                # Render the actual HTML/JS with Chromium and bridge fetch calls
                # to the REAL loopback API through the Python test harness.
                def host_api(url, options=None):
                    options=options or {}
                    con = http.client.HTTPConnection('127.0.0.1',PORT,timeout=5)
                    con.request(options.get('method','GET'),url,options.get('body'),
                                options.get('headers',{}))
                    res=con.getresponse()
                    body=json.loads(res.read());status=res.status;con.close()
                    return {'status':status,'body':body}
                page.expose_function('hostApi',host_api)
                markup=(ROOT/'scheduling_ui/index.html').read_text(encoding='utf-8')
                markup=markup.replace('<link rel="stylesheet" href="/assets/app.css">','')
                markup=markup.replace('<script src="/assets/app.js" defer></script>','')
                page.set_content(markup,wait_until='load')
                page.add_style_tag(path=str(ROOT/'scheduling_ui/app.css'))
                page.evaluate('''() => { window.fetch = async (path,options) => {
                    const r = await window.hostApi(path,options);
                    return {ok:r.status>=200&&r.status<300,status:r.status,
                            json:async()=>r.body};
                }; return true; }''')
                page.add_script_tag(path=str(ROOT/'scheduling_ui/app.js'))
                page.locator('#credential').fill(secret)
                page.locator('#login-form button[type=submit]').click()
                page.get_by_role('button',name='Escolher horário').click()
                page.wait_for_selector('#priorities button')
                assert page.locator('#priorities button').count()>=2
                assert page.get_by_role('button',name='Voltar às preferências').is_visible()
                page.get_by_role('button',name='Voltar às preferências').click()
                page.get_by_role('button',name='Escolher dia').click()
                assert page.locator('#priorities button').count()>=2
                page.locator('#priorities button').first.click()
                page.wait_for_selector('#options button')
                assert page.locator('#options button').count() >= 4  # 3 slots + decline
                page.locator('#options button').first.click()
                assert page.locator('#confirmation').is_visible()
                page.locator('#confirm').click()
                page.locator('#result').get_by_text('Horário registrado').wait_for()
                assert page.locator('#result').is_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(OUT),full_page=True)
                print('CHROMIUM_UI_WITH_REAL_API_BRIDGE: PASS')
                print('JOURNEY: login > time menu > back > day menu > date > slot > confirm local > mobile width')
                print('SCREENSHOT:',OUT)
                browser.close()
        finally:
            server.terminate()
            try: server.wait(timeout=5)
            except subprocess.TimeoutExpired: server.kill();server.wait()
