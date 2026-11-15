# Auditoria dos controles antes do ensaio — 14/11/2026

## Supervisor

Render get_service confirmou nexus-agenda-login-teste executando mobile_calendar_auth_wsgi:application, não operator_supervisor_wsgi. A aplicação mobile recusa caminhos fora de PUBLIC_ROUTES. O supervisor tem controles de sessão, CSRF, origem, prazo e custódia, mas não foi comprovado ativo no serviço conectado. REFRESH exige perfil finito8100s/run_id e PostgresPilotRefreshFence; CANCEL/RESCHEDULE recusam configuração sem essa custódia. Não basta alterar o startCommand ou habilitar flags: autorização do fence e janela ainda precisam ser provisionadas/validadas pelo processo privado.

## Destinatários de teste

operator_whatsapp_send._config fixa a linha de testes1368227223044885, exige rota exata clínica→linha e um único NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO. _validate exige igualdade exata do destinatário antes do claim/HTTP. Isso é envio individual autorizado, não um grupo WhatsApp com quatro pacientes. Não houve leitura dos valores secretos nem confirmação da configuração real de todos os participantes. Nenhum envio foi realizado.

## Aceite prévio do profissional

family_professional_notice.notify_applied_booking consulta operação CREATE aplicada e só então avisa o profissional. Seu recibo não é um aceite anterior ao agendamento ou à confirmação do paciente. family_calendar_write_pg tem confirmação retida e valida autoridade de agenda, mas a inspeção dos arquivos disponíveis não identificou o registro autenticado do aceite profissional exigido pelo piloto. A busca GitHub no branch padrão por professional_acceptance também não trouxe resultados; isso não prova ausência em todo o repositório ou em outros branches.

Tratar como requisito operacional pendente, não como controle validado. Antes de confirmar ao paciente: exigir aceite de profissional autenticado, vinculado a operação/slot/contato/versão; validade limitada, proteção contra replay, idempotência e revogação/alteração do slot. A sessão administrativa ou aprovação da configuração não substitui o aceite. Não implementar uma liberação global que contorne esse vínculo.

## Testes e limites

4/4 testes PASS em test_pilot_control_audit_20261114.py: sender desabilitado por padrão; destinatário diferente recusado antes de claim/HTTP; aviso profissional desabilitado não envia; supervisor desabilitado não compõe runtime. São testes locais com transportes substituídos, sem provider/dados reais. Não comprovam E2E nem entrega.

A vigência da configuração às15h apenas remove um bloqueio temporal. Não resolve supervisor/custódia, participantes ou aceite profissional. Piloto completo continua pendente dessas integrações.
