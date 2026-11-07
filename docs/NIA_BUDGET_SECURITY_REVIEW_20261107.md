# Revisão de segurança — orçamento NIA / PR #225

Data: 2026-11-07. Escopo: inspeção estática do protótipo `nia_pilot_budget.py` e seus testes; **não** é auditoria externa nem liberação para uso pago.

## Evidências verificadas
- Workflow `NIA OpenAI offline unit tests`, execução #49: sucesso no GitHub Actions.
- SQLite usa `BEGIN IMMEDIATE` para serializar reservas no mesmo arquivo, `synchronous=FULL`, limite persistido e IDs idempotentes.
- Reservas não são reembolsadas automaticamente; confirmações de custo não liberam saldo.
- `nia_openai_adapter.py` bloqueia a rota de transporte pago.

## Bloqueios P0 para ativação paga
1. **Recriação silenciosa do banco**: o construtor cria automaticamente tabelas e limite caso o arquivo SQLite não exista. Apagar, mover ou trocar o arquivo pode reiniciar o orçamento em US$ 5, sem detectar o histórico anterior. Exigir provisionamento explícito e armazenamento externo independente antes de habilitar pagamentos.
2. **Multi-host e volume efêmero**: transações SQLite não garantem limite global entre máquinas, réplicas, contêineres ou volumes distintos. Fixar um único ledger durável com backup, sem réplicas de escrita, ou usar PostgreSQL com controle transacional global.
3. **Estimativa de pior caso**: não existe estimador verificado para custo máximo por solicitação, nem tarifário versionado, nem controle de cobranças fora deste adaptador. O teto local não é teto de fatura.
4. **Conciliação externa**: `confirm_cost` aceita uma referência de evidência fornecida pelo chamador, mas não verifica dados de faturamento do provedor. Falta integração autenticada, rastreabilidade e tratamento de divergências.
5. **Idempotência de chamadas externas**: a chave de reserva não comprova deduplicação no provedor; em timeout, não reenviar sem reconciliação.
6. **Privacidade**: a flag `synthetic=True` é declaração do chamador, não classificador confiável de dados pessoais. Nenhuma mensagem real de paciente deve ser enviada.

## Ordem de execução sugerida
- P0: manter bloqueio de rede paga.
- P1: separar criação do ledger de sua abertura; impedir recriação automática e testar perda do arquivo.
- P2: escolher armazenamento durável global e validar recuperação após reinício/perda de disco.
- P3: testar custo máximo, conciliação externa, limites e política de STOP com dados sintéticos.
- P4: revisão independente antes de qualquer ativação de API real.

## Critério de conclusão
Nenhuma aprovação de deploy ou gasto decorre desta revisão. Os testes demonstram apenas os cenários locais exercitados; o piloto operacional do NEXUS continua separado.
