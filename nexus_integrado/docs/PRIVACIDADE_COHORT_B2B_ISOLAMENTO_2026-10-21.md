# NEXUS — Painel com coorte real de pacientes e vínculo comercial por clínica

Data da implementação: 21/10/2026. Código em `release/nexus-offline-pilot-candidate-20261021`, PR #25, sem merge.

## Problema 1: ocultação incompleta de poucos pacientes

Antes, `read_six_fronts_offline_clinic_dashboard` suprimia a quantidade de pacientes atendidos e a estimativa de cobrança somente quando `guarded_dashboard` suprimia os indicadores de agenda. Esse controle usava números de vagas — por exemplo, 100 horários e 60 ocupações poderiam permitir mostrar **apenas 1 paciente distinto** no mês. Capacidade de agenda e coorte real de pacientes são populações diferentes.

**Correção:** a prévia agregada verifica tanto a supressão por horários quanto `accounting['patients_unique'] < minimum_cohort`. Oculta `unique_patients_served_in_mock_month` e `simulated_statement_estimate_brl` quando **qualquer** um dos dois critérios é insuficiente. O controle não reescreve os registros internos, não altera a contagem por paciente único para cobrança, não bloqueia revisão de custos e não aprova envio/fatura. O retorno inclui flags técnicas, sem texto clínico.

Testes abordam zero, 1, 9, 10 e mais pacientes, limites configurados, duas mensagens para o mesmo paciente, muitos horários versus poucos pacientes, poucas vagas com muitos pacientes, e isolamento de clínica. Atenção: limiar não é anonimização formal; produção exige avaliação LGPD e políticas contra inferência por diferenças entre relatórios.

## Problema 2: oportunidade comercial sem vínculo explícito à clínica

`B2BLead` não contém uma coluna própria `clinic_id`: o pipeline individual verifica etapa/consentimento, mas o coordenador de seis frentes poderia receber acidentalmente uma oportunidade de outro tenant enquanto elaborava um resumo de demonstração fictícia.

**Correção:** novo `lead_tenant_binding.py` com `seal_mock_lead_scope` e `validate_mock_lead_scope` gera/verifica vínculo HMAC de **clínica, identificador opaco de oportunidade e período de validade**, com limite de uma hora e chaves de fixtures de 32+ bytes. `six_fronts_integrated_flow.assess_integrated_six_fronts_offline` exige esse vínculo antes de avaliar o lead e gerar qualquer enquete.

Não são credenciais oficiais e **não substituem** permissão empresarial nem consentimento do paciente, ainda conferidos em verificações distintas. O código não contém endereço, nome, contato ou dado médico. Assinatura é atestado do emissor da fixture — um operador malicioso com a chave pode produzir tokens; a chave jamais deve ser fornecida por usuário HTTP nem enviada a GitHub. Um sistema real precisa associação persistente por tenant, usuário autenticado e auditoria.

## Efeito nas seis frentes

1. **Segurança/LGPD:** suprime coortes reais pequenas e reduz a possibilidade de misturar dados comerciais de clínicas diferentes em relatórios fictícios.
2. **Agenda e recuperações:** decisão de enquete continua somente fictícia; não cria disponibilidade real, não confirma eventos.
3. **Integrações:** mantém a fronteira sem Google/Meta ativo; vínculo comercial HMAC é local e não realiza rede.
4. **Cobrança:** contagem bruta e encerramento mensal continuam no livro financeiro protegido; o painel público/gerencial agregado oculta amostras pequenas; custo de mensagem é interno, preço é por clínica e paciente distinto atendido.
5. **Captação:** cada lead de demonstração passa a ter vínculo tipado/assinado ao respectivo tenant, sem contato empresarial automático.
6. **Experiência do paciente/profissional:** painel mantém consulta gerencial agregada e briefing curto separado em somente motivo, primeira consulta/retorno e exames/quais.

## Arquivos

- `nexus_adaptacao/integrated_offline_dashboard.py`
- `tests/test_integrated_offline_dashboard.py` (+12)
- `nexus_adaptacao/lead_tenant_binding.py`
- `nexus_adaptacao/six_fronts_integrated_flow.py`
- `tests/test_six_fronts_integrated_flow.py` (+10)
- `tests/test_lead_tenant_binding.py` (+19)

**Contagem final da regressão:** deve ser registrada a partir do último GitHub Actions aprovado, não pressuposta neste documento.

## Restrições

Todos os dados usados são fictícios, bancos locais SQLite e verificações sem efeitos externos. `main`, Render, Google Agenda, WhatsApp, cobranças, pacientes reais e NÁUTILOS **não foram alterados**. Nenhum token OAuth ou segredo de produção adicionado. PR deve permanecer em rascunho até revisão humana.
