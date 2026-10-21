# NEXUS — Segunda rodada das 10 frentes

**Data de referência:** 20 de outubro de 2026 (horário brasileiro); **status:** desenvolvimento offline, não implantado.

## Linha de base, entregas e números

- Origem conservada: `Assistente_NEXUS_10_Frentes_1364_Testes_2026-10-20.zip`.
- Código adicional: `channel_presentation.py`, `briefing_contract.py`, `cost_guardrails.py`, `lead_pipeline.py`, `integration_envelope.py`, `ten_fronts_release.py`, `capacity_value.py`.
- Inclui `tests/test_ten_fronts_round2.py`, `demo_ten_fronts_round2.py` e `docs/RODADA_2_10_FRENTES_2026-10-20.md`.
- **70 testes novos executados e aprovados**.
- Regressão atual em cinco shards: 223 + 229 + 293 + 241 + 217 = **1.203 testes**, todos OK.
- Suíte histórica executada separadamente: **231 testes OK**.
- **Total comprovado de testes atuais + históricos nesta rodada: 1.434, todos OK**, somando shards não sobrepostos. Não rodamos suíte monolítica em um único processo.
- Testes verificam funcionalidades do protótipo e o contrato local, **não garantem operação externa**.

## Resultados de produto

1. Menus WhatsApp preparados de forma conservadora: até 3 botões, até 10 linhas de lista, 8 vagas por página mais paginação. Escolha não agenda nem confirma, segundo clique separado obrigatório.
2. Briefing estritamente com três informações; dados de cadastro e histórico são descartados da visualização. Campo desconhecido não é inventado.
3. Webhook assinado HMAC-SHA256 sobre bytes originais antes de JSON; roteamento de lote apenas a uma clínica; sem repassar identidade de pacientes.
4. Orçamento de custo variável estimado com arredondamento conservador para bloquear casos acima do teto antes da operação; não altera preços contratados.
5. Funil B2B de clínica com permissão explícita de contato, diagnóstico necessário para proposta de piloto e gate de prontidão do piloto.
6. Valor operacional de ocupação e recuperação não soma a antecipação como novo agendamento, não infere receita.
7. Matriz de dez frentes exige referências e nunca emite autorização automática para produção.

## Limitações e integrações externas

- Meta WhatsApp Cloud API: sem credenciais reais, token, número aprovado, webhook publicado ou mensagens enviadas.
- Google Calendar: sem OAuth do servidor por clínica, sem escrita real e sem prova de reconciliação distribuída.
- Sem operação com pacientes, faturamento ou prospecção real; dados na demonstração fictícios.
- Segurança/escala de produção, LGPD, backup, monitoramento, revogação e piloto dependem de execução externa e autorização.
- Os 9 controles de produção continuam **não comprovados**, mesmo que as 1.434 asserções locais passem.

## Integração GitHub

A pasta de origem do repositório `main` correspondia ao pacote de 1.231 testes. Criar commit separado de integração comparando a versão atual com esse marco; atualizar o repositório sem apagar a base. Validar CI, revisão e permissão antes de mesclar `main`. Não ativar GitHub CI externo sem motivo.

**NÁUTILOS:** sem alteração.
