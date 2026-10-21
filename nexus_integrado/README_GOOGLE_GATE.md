# Assistente NEXUS — Barreira segura de leitura de várias agendas

**Etapa entregue em 20/10/2026:** módulo `nexus_adaptacao/google_gate.py`, helper `make_historical_scope_reader` em `integrated_google.py`, novos testes e demonstração fictícia. Somente leitura, **sem qualquer confirmação real no Google Agenda**, sem WhatsApp e sem pacientes reais.

## O risco que esta etapa resolve

Uma clínica pode ter várias agendas (por profissional e unidade). Se o sistema lê apenas uma e limpa os bloqueios da outra, oferece horários ocupados. A barreira nova exige que **todas as combinações profissional–unidade presentes nas vagas configuradas estejam associadas a uma agenda de testes distinta**, que toda vaga futura esteja coberta pela janela lida e que TODAS as leituras sejam válidas, antes de gravar qualquer bloqueio novo no SQLite. Se uma leitura falhar, a transação inteira volta ao estado anterior e a ação do paciente falha fechada.

Não se inferem horários disponíveis de um calendário vazio: as vagas continuam vindo somente do cadastro explícito do NEXUS. Bloqueios de outras fontes (`ics:` etc.) são preservados. Não armazenamos títulos, descrição, endereço eletrônico, nomes de pacientes ou texto clínico vindo da API Google. As confirmações são **somente locais**.

## Como executar sem serviços externos

Na pasta `nexus_integrado`:

```bash
python demo_google_gate.py
python -m unittest discover -s tests -p 'test_google_gate*.py' -q
python run_tests.py
```

O demo cria uma clínica temporária fictícia, abre uma enquete local para 10h, simula um compromisso Google nesse horário antes do clique, recusa o aceite e verifica que a consulta antiga permanece. Nenhuma rede ou credencial é usada na demonstração.

## Ponto de integração (preparado; NÃO ligado automaticamente)

Em um ambiente local com OAuth SOMENTE LEITURA devidamente autorizado para agendas separadas de teste:

```python
from nexus_adaptacao.google_gate import CalendarScope, make_scheduling_refresh
from nexus_adaptacao.integrated_google import make_historical_scope_reader
from nexus_adaptacao.scheduling_service import SchedulingService

scopes = [
    CalendarScope('ID_EXPLICITO_AGENDA_TESTES_1', 'profissional-1', 'unidade-1'),
    CalendarScope('ID_EXPLICITO_AGENDA_TESTES_2', 'profissional-2', 'unidade-2'),
]
reader = make_historical_scope_reader(
    state_dir='/PASTA_PRIVADA_OAUTH_NEXUS', lookahead_days=45)
service = SchedulingService(
    '/PASTA_PRIVADA/nexus_agenda_demo.sqlite',
    refresh=make_scheduling_refresh(scopes, reader))
```

O helper exige os escopos OAuth de leitura já existentes na v0.9 (`READ_SCOPES`), rejeita `primary` e não inicia o navegador. O processo Work ainda precisará configurar OAuth e o calendário específico de TESTES com autorização explícita; nenhuma credencial deve ser fornecida no chat ou dentro do ZIP.

## Limitações importantes antes de uso em clínicas reais

- A sincronização conservadora NÃO detecta garantidamente alterações que aconteçam **depois** da leitura, nem reserva um horário no Google. Para agendar de verdade, é preciso escrita controlada, revalidação junto ao Google na hora da operação, tratar concorrência, versões/ETags e compensação de falhas.
- A consulta de todas as agendas ocorre dentro da transação SQLite local. Em redes lentas isso pode segurar o banco e provocar timeouts. É uma proteção de consistência para o piloto local, NÃO arquitetura pronta para produção concorrente.
- Uma consulta local refletida também no calendário externo pode aparecer como ocupação duplicada; definir reconciliação bidirecional e vínculo seguro dos IDs antes de ligar o sistema a agendamentos existentes.
- A configuração precisa conter TODAS as combinações futuro-profissional/unidade e uma janela abrangente. Em caso contrário a operação é recusada, mesmo que a API Google responda 200.
- Respostas Google vazias não comprovam que uma vaga foi liberada (permissões insuficientes, fuso, janela, calendário equivocado etc.). Configurar, testar e auditar cada clínica.
- Falta concluir política de credenciais, retenção, consentimento, observabilidade e LGPD. O NEXUS não está pronto para atender pessoas reais ou ficar em funcionamento 24h.

## Próximas prioridades

1. Auditoria de reconciliação entre marcação local e evento externo, inclusive eventos recorrentes e alteração por terceiros.
2. Simulação de escrita protegida com abstração de provedor e falhas injetadas, **sem realizar requisições POST/PATCH/DELETE ao Google real** antes de autorização específica.
3. Testes de carga e concorrência no modelo transacional e otimização de janela de leitura.
4. Integração do mensageiro oficial, consentimento, webhooks autenticados, segurança de dados e implantação.
