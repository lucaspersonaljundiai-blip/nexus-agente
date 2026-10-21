# Assistente NEXUS — Reconciliação externa e simulador de gravação (offline)

**Escopo:** nova etapa após Google Gate / 836 testes. São dois componentes
ADITIVOS e independentes, para usar apenas com dados fictícios. Eles **não**
iniciam OAuth, enviam WhatsApp, criam compromissos reais nem liberam bloqueios
automaticamente.

## Arquivos novos

- `nexus_adaptacao/reconciliation.py`: `reconcile()` recebe o banco local,
  configuração completa de escopos, snapshots GoogleBusySnapshot recentes e
  vínculos externos fornecidos explicitamente por uma camada confiável.
  Retorna SOMENTE contagens e códigos agregados. Recusa dados incompletos,
  vencidos ou repetidos. Nunca deduz que dois registros são o mesmo paciente
  apenas porque coincidem no horário.
- `nexus_adaptacao/mock_calendar_writer.py`: `SQLiteMockCalendar`, um **provedor
  fictício**, usa `BEGIN IMMEDIATE`, revisão de calendário esperada, versão de
  evento esperada, prevenção de conflito por profissional e idempotência
  persistente. Cria, move e cancela **somente no SQLite de demonstração**.
- `tests/test_reconciliation.py` e `tests/test_mock_calendar_writer.py`: 45
  testes novos, cobrindo cobertura, vínculos inválidos, mudanças externas,
  falhas simuladas, reinício, concorrência e replay idempotente.
- `demo_reconciliation.py`: demonstração integralmente fictícia, sem rede.

## Executar

```bash
cd nexus_integrado
python run_tests.py
python demo_reconciliation.py
```

O runner executa separadamente as suítes histórica e atual, sem misturar as
contagens. Esta versão contém **231 testes históricos e 650 atuais: 881 no total**.

## Restrições IMPORTANTES

1. O nome `VerifiedMirrorLink` representa **uma afirmação de vínculo feita pelo
   chamador**. A API de leitura existente é anonimizada e **não autentica essa
   afirmação**. Somente uma futura camada administrativa confiável, com
   identidade, trilha de autoria e evento externo verificado, poderá produzir
   vínculos reais. Nunca construir vínculos automaticamente pelo horário.
2. A reconciliação não altera os bloqueios externos usados pelo motor.
   A presença do mesmo horário em dois lugares continua bloqueando agendamentos
   até que haja uma política validada de espelhamento, identidade e atomicidade.
3. A versão do `SQLiteMockCalendar` é um número no banco **fictício** e **não é**
   ETag/versão real do Google Calendar. O comportamento Google deverá ser
   comprovado contra documentação vigente da API e credenciais de teste
   separadas. A revisão por calendário simulada não equivale a reserva
   transacional garantida por um provedor externo.
4. Um commit no provedor real e outro no banco local não são uma única
   transação; antes da produção, implementar máquina de estados pendente,
   reconciliação após falha, idempotência do lado do provedor ou compensação
   segura, tratamento de operações concorrentes e intervenção humana.
5. Esta simulação não prova atendimento 24h, conformidade LGPD nem segurança
   para pacientes reais; ainda faltam credenciais, webhooks, logs privados,
   permissões, monitoramento, backup, testes de carga, hospedagem e aprovação.

**Ordem de próximos passos:** construir saga durável para a escrita bifásica
(simular falha entre commit externo e local); preparar testes de concorrência
com API oficial em calendário exclusivamente de TESTES; só depois ativar
operações reais com autorização explícita.
