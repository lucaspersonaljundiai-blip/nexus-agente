# NEXUS — Candidato de integração (21/10/2026)

**Estado:** pacote para **revisão técnica**, não produção e não piloto com pessoas reais. `main` permanece intocada. O projeto é o **Assistente NEXUS para Clínicas de Atendimento Especializado**, multiespecialidades, e está totalmente separado do NÁUTILOS.

## Por que esta branch existe

Durante o desenvolvimento, a sequência de PRs #7 e #9–#14 acumulou mudanças em várias branches empilhadas sobre a `main`, enquanto o Work deixou o adaptador de demonstração web fictícia no PR #8, em branch irmã do PR #9.

Esta branch **release/nexus-consolidado-demo-20261021** deriva da ponta do PR #14 e incorpora **apenas os quatro arquivos do PR #8**, copiados sem alterar sua lógica: `hosted_demo.py`, `requirements-hosted-demo.txt`, `tests/test_hosted_demo.py` e `docs/HOSPEDAGEM_DEMO_WORK.md`. Ela integra duas trilhas para que o GitHub execute uma suíte comum. Nenhum merge na `main` foi feito.

## Fluxos que precisam continuar separados

1. **Motor clínico/agenda:** os módulos simulam disponibilidade, enquetes, confirmação em duas etapas, cancelamento e recuperação, mas **não** confirmam vaga em Google Agenda real. Antes de qualquer envio ou escrita real, servidor autenticado deve recarregar disponibilidade, validar autorização, tratar concorrência e reconciliar confirmação.
2. **Briefing restrito ao profissional:** contém **exclusivamente** (a) motivo da consulta, (b) primeira consulta ou retorno, (c) se há exames e quais. Os quatro campos técnicos usados para implementar as três informações não autorizam acrescentar cadastro, histórico, contato ou notas ao briefing; estes ficam em outras áreas.
3. **Segurança entre clínicas:** menus assinados e HMAC/SQLite são **demonstrações locais**. Uma clínica não pode selecionar agenda, contas, opções de enquete, custos nem pacientes de outra. A pausa de emergência e as concessões de operador são simuladas; não são login, OAuth, MFA ou identidade humana comprovada.
4. **Cobrança:** uma assinatura por clínica, com franquia por paciente distinto atendido, independentemente de marcar consulta ou não. Mensagens/token/custos de IA influenciam margem interna, **nunca** a unidade de cobrança exibida ao cliente. Projeções e valores são fictícios e precisam de validação antes da venda.
5. **Captação:** nenhuma abordagem automática de pessoa ou clínica. Exigir consentimento empresarial verificável, diagnóstico, estágio comercial coerente e aprovação financeira antes de uma proposta; programa de clínicas fundadoras continua hipótese.

## Demonstração hospedável da branch PR #8

- **Somente dados fictícios versionados**, GET/HEAD, rota inicial `/`, `/healthz`, `/api/demo` e `/style.css`. O app não lê SQLite nem recebe paciente ou contato.
- A aplicação WSGI `nexus_integrado/hosted_demo.py` foi importada integralmente sem reescrita, para evitar conflito com motor e rota de autenticação.
- Instalação prevista para sandbox: `pip install -r nexus_integrado/requirements-hosted-demo.txt`.
- Inicialização prevista: `gunicorn --chdir nexus_integrado hosted_demo:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30 --limit-request-line 2048 --limit-request-field_size 4096`.
- Exigir implantação **manual**, sem auto-deploy e sem qualquer segredo ou dado real. Usar infraestrutura/gratuidade aprovadas, sem configurar outro recurso pago.
- A existência dessa branch **não prova** conexão da hospedagem. O Render retornou URL de repositório privada inacessível na tentativa anterior; precisa de autorização GitHub → Render, dentro do workspace escolhido pelo responsável. **Não tornar público** o repositório.
- A hospedagem fictícia pode ser demonstrada publicamente após revisão, mas **não** corresponde ao sistema completo de atendimento.

## Validação

- Base independente anterior verificada no PR #14: **1.744 testes offline aprovados**.
- O PR #8 possuía **6 testes** do adaptador de hospedagem, distintos do motor. Espera-se **1.750 testes** depois da união. **Confirmar resultado somente com CI da branch consolidada**, não estimar aprovação.
- Workflow do repositório: `.github/workflows/nexus-pr-regression.yml`; executa `cd nexus_integrado && python scripts/run_test_shards.py`.
- Verificação dirigida: `cd nexus_integrado && python -m unittest discover -s tests -p test_hosted_demo.py -v`.
- Depois do CI, revisar diffs, segredos, dependências e ausência de funcionalidades de escrita expostas por qualquer rota pública.

## Sequência prática para o Work, somente quando autorizado

1. No Render, selecionar o workspace correto e autorizar o GitHub app para o **repositório privado `nexus-agente`**, sem ampliar para os outros repositórios.
2. Depois da revisão do pacote, apontar uma implantação **gratuita/manual** somente para `hosted_demo:application` numa branch explicitamente escolhida para sandbox, nunca para o servidor interno com dados de pacientes.
3. Testar `GET /healthz`, `GET /api/demo` e `POST /api/demo` (deve retornar **405**); confirmar no painel o serviço `live` sem dependências de banco/segredos.
4. Antes do piloto verdadeiro: OAuth Google por clínica em calendário separado de testes, sandbox Meta WhatsApp, webhooks validados, autenticação humana, segregação de tenants, backup/restauração, LGPD, runbook e revisão dos nove gates de produção.
5. **Não mesclar o PR de consolidação em `main`** até revisar e aprovar a arquitetura e os riscos, apesar de CI verde.

Nenhuma implantação, consulta real, envio, fatura, contratação ou alteração no NÁUTILOS foi executada nesta consolidação.
