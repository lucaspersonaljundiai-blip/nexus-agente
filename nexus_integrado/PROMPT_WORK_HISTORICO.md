# Próxima integração — histórico individual Assistente NEXUS

Continue a partir do código deste pacote, preservando motores anteriores. Não confundir NEXUS com o projeto NÁUTILOS.

## Novo módulo
- `nexus_adaptacao/patient_history.py` e 27 testes de `tests/test_patient_history.py`.
- Histórico de **todos os pacientes**, ordenado por consultas e eventos; motivo informado da consulta, retorno, exames previstos versus exames apresentados, datas, convênio e plano por atendimento.
- Identificadores de pacientes fictícios, sem nome/telefone. O histórico não é prontuário eletrônico.
- Respeitar distinção entre informação declarada pelo paciente e conferida pelo profissional.
- Atores de remarcação/cancelamento separados: paciente, clínica e NEXUS; não criar rótulos de comportamento.

## Próximas tarefas (quando autorizado)
1. Revisar compatibilidade com código histórico 0.9 e com os módulos atuais, mantendo o comportamento aprovado.
2. Integrar dados da agenda com IDs consistentes por paciente/atendimento e fluxo de retorno, SEM inserir texto clínico na descrição de eventos Google.
3. Criar autenticação real por identidade e papel, não depender do `HistoryPrincipal` construído por usuário ou cliente HTTP. Privilégios clínicos apenas à equipe autorizada.
4. Reavaliar LGPD e requisitos de prontuário: criptografia em repouso, chaves, auditoria de leituras, retificação sem apagar trilhas, minimização, política de retenção, consentimentos/base legal, backup e isolamento entre clínicas.
5. Desenvolver vista administrativa para todos os pacientes e briefing clínico restrito, com datas e origens visíveis. Evitar notas sensíveis no dashboard financeiro.
6. Testar com dados fictícios; não importar cadastros reais nem enviar WhatsApp ou alterar Google Agenda real sem autorização.
7. Executar suíte completa novamente no ambiente de implantação. Os resultados dos 27 testes novos não representam verificação dos testes históricos 0.9.
