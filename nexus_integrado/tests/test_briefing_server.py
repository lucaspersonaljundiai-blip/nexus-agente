"""Integração do briefing com o banco, a API local e abas isoladas (fictício)."""
import json
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import tempfile
import unittest

from briefing_demo_server import make_handler, HTML
from demo_briefing_integrado import seed
from nexus_adaptacao.access import AccessStore
from nexus_adaptacao.patient_history import HistoryPrincipal, PatientHistoryStore
from nexus_adaptacao.briefing_view import build_briefing_view

class TestBriefingServer(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.store=PatientHistoryStore(Path(tmp.name)/'hist.sqlite')
        self.auth=AccessStore(Path(tmp.name)/'auth.sqlite')
        self.doc=seed(str(self.store.path),str(self.auth.path))
        self.other=self.auth.issue('outra_clinica',role='clinic_admin')
        self.viewer=self.auth.issue('clinica_demo',role='viewer')
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.store,self.auth))
        self.worker=Thread(target=lambda:self.server.serve_forever(poll_interval=.01),daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join,3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self,path,method='GET',token=None,payload=None,headers=None):
        conn=HTTPConnection('127.0.0.1',self.server.server_port,timeout=4)
        h=dict(headers or {})
        if token:h['Authorization']='Bearer '+token
        if payload is not None:
            h['Content-Type']='application/json'
            payload=json.dumps(payload)
        conn.request(method,path,body=payload,headers=h)
        res=conn.getresponse();body=res.read();code=res.status;hd=dict(res.getheaders());conn.close()
        return code,hd,body

    def test_auth_required(self):
        self.assertEqual(self.request('/api/appointments')[0],401)
        self.assertEqual(self.request('/api/briefing?appointment_ref=maria_proxima')[0],401)
        self.assertEqual(self.request('/api/observations',method='POST',payload={'appointment_ref':'maria_proxima','content':'Nota'})[0],401)

    def test_viewer_forbidden(self):
        self.assertEqual(self.request('/api/appointments',token=self.viewer.secret)[0],403)

    def test_eight_separate_tabs_and_three_fields_from_same_source(self):
        code,hd,raw=self.request('/api/briefing?appointment_ref=maria_proxima',token=self.doc.secret)
        self.assertEqual(code,200)
        self.assertIn('no-store',hd['Cache-Control'])
        data=json.loads(raw)
        self.assertEqual(data['status'],'pronto')
        self.assertEqual(data['nome_exemplo'],'Maria Oliveira')
        self.assertEqual(data['resumo_whatsapp']['exames'],'Raio-X e ressonância do joelho')
        self.assertEqual(data['resumo_whatsapp']['exames'],data['painel']['resumo']['exames'])
        self.assertEqual(set(data['painel']['resumo']), {'motivo','retorno','exames'})
        self.assertEqual(data['painel']['historico']['consultas_realizadas'],1)
        self.assertEqual(data['painel']['historico']['consultas_reagendadas'],1)
        self.assertEqual(len(data['painel']['observacoes']),1)
        self.assertEqual(set(data['painel']),{'resumo','historico','consultas','alteracoes','exames','convenio','observacoes','prontuario'})

    def test_html_places_metrics_inside_history_tab_only(self):
        page=HTML.read_text(encoding="utf-8")
        self.assertIn("['historico','Histórico']",page)
        self.assertIn("if(tab==='historico')",page)
        self.assertIn("const h=p.historico",page)
        self.assertNotIn("p.resumo.historico",page)
        self.assertNotIn('id="metrics"',page)
        self.assertNotIn("Observações anteriores disponíveis:",page)

    def test_api_never_includes_history_or_notes_in_briefing(self):
        code,_,raw=self.request('/api/briefing?appointment_ref=maria_proxima',
                                token=self.doc.secret)
        self.assertEqual(code,200)
        data=json.loads(raw)
        for scope in (data['resumo_whatsapp'],data['painel']['resumo']):
            self.assertEqual(set(scope),{'motivo','retorno','exames'})
            self.assertNotIn('convenio',str(scope).lower())
            self.assertNotIn('consultas_realizadas',str(scope))
        self.assertIn('consultas_realizadas',data['painel']['historico'])
        self.assertIn('observacoes',data['painel'])

    def test_two_patients_different_history(self):
        code,_,raw=self.request('/api/appointments',token=self.doc.secret)
        self.assertEqual(code,200)
        self.assertEqual(len(json.loads(raw)['consultas']),2)
        code,_,raw=self.request('/api/briefing?appointment_ref=joao_proxima',token=self.doc.secret)
        self.assertEqual(code,200)
        data=json.loads(raw)
        self.assertEqual(data['resumo_whatsapp']['exames'],'Não')
        self.assertEqual(data['resumo_whatsapp']['retorno'],'Não')
        self.assertEqual(data['painel']['historico']['consultas_realizadas'],0)

    def test_note_saved_to_same_source_and_visible_next_read(self):
        code,_,_=self.request('/api/observations',method='POST',token=self.doc.secret,
                payload={'appointment_ref':'maria_proxima','content':'Nova nota do médico de teste'})
        self.assertEqual(code,201)
        data=json.loads(self.request('/api/briefing?appointment_ref=maria_proxima',token=self.doc.secret)[2])
        self.assertEqual(len(data['painel']['observacoes']),2)
        self.assertEqual(data['painel']['observacoes'][-1]['conteudo'],'Nova nota do médico de teste')
        self.assertNotIn('Nova nota do médico',str(data['resumo_whatsapp']))

    def test_clinic_isolation(self):
        self.assertEqual(self.request('/api/appointments',token=self.other.secret)[0],200)
        raw=self.request('/api/appointments',token=self.other.secret)[2]
        self.assertEqual(json.loads(raw)['consultas'],[])
        self.assertEqual(self.request('/api/briefing?appointment_ref=maria_proxima',token=self.other.secret)[0],404)
        self.assertEqual(self.request('/api/observations',method='POST',token=self.other.secret,payload={'appointment_ref':'maria_proxima','content':'invasão'})[0],400)

    def test_denies_invalid_write(self):
        for payload in ({'appointment_ref':'maria_proxima','content':' '},
                        {'appointment_ref':'maria_proxima','content':'x'*501},
                        {'appointment_ref':'maria_proxima','content':'ok','role':'clinician'}):
            with self.subTest(payload=str(payload)[:25]):
                self.assertEqual(self.request('/api/observations',method='POST',token=self.doc.secret,payload=payload)[0],400)

    def test_wrong_origin_and_host(self):
        self.assertEqual(self.request('/api/appointments',token=self.doc.secret,headers={'Origin':'https://malicioso.teste'})[0],403)
        self.assertEqual(self.request('/api/appointments',token=self.doc.secret,headers={'Host':'outro.exemplo'})[0],403)

    def test_no_patient_data_in_public_html(self):
        code,_,body=self.request('/')
        self.assertEqual(code,200)
        self.assertNotIn(b'Maria Oliveira',body)
        self.assertNotIn(self.doc.secret.encode(),body)
        self.assertIn(b'Authorization',body)
        self.assertNotIn(b'localStorage',body)
        self.assertNotIn(b'sessionStorage',body)

    def test_api_get_parameters_restricted(self):
        self.assertEqual(self.request('/api/appointments?clinic_id=clinica_demo',token=self.doc.secret)[0],400)
        self.assertEqual(self.request('/api/briefing?appointment_ref=maria_proxima&appointment_ref=joao_proxima',token=self.doc.secret)[0],400)

    def test_no_external_integrations_declared(self):
        code,_,raw=self.request('/healthz')
        self.assertEqual(code,200)
        data=json.loads(raw)
        self.assertFalse(data['whatsapp_connected'])
        self.assertFalse(data['google_connected'])
        self.assertFalse(data['production_ready'])

if __name__=='__main__':unittest.main()
