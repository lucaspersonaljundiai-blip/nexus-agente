# Assistente NEXUS — 10 frentes coordenadas (20/10/2026)

> Documento de sincronização. **NÃO implantação.** Esta branch partiu de `main` em `1fdd98a`, que preserva versão anterior (1.231 testes). O pacote mais recente está salvo na Biblioteca do Projeto Nexus, não foi importado integralmente no GitHub.

## Fonte de verdade para a próxima integração
- Biblioteca: `/Projeto Nexus/Assistente_NEXUS_10_Frentes_1364_Testes_2026-10-20.zip`.
- SHA-256 do arquivo: `2014753f70d1ce54879d562120a8c4b305f70a6aa4709097ed6bb5a40bbd5dc8`.
- Partiu do arquivo anterior `Assistente_NEXUS_Cobranca_Por_Clinica_1321_Cobertura_2026-10-20.zip`.
- Nova entrega possui **43 testes adicionais** em `tests/test_ten_workstreams.py`.
- Regresso executado em 5 shards atuais (226, 224, 257, 244, 182) e históricos (231): **1.364 aprovados**, sem contagem duplicada. Foi usado runner determinístico, não comando único.
- Ficheiros novos: `financial_scenarios.py`, `pilot_readiness.py`, `aggregate_metrics.py`, `lead_qualification.py`; documentação de 10 frentes e demonstração offline.
- Nenhum webhook Meta/Google real foi conectado; nenhum paciente foi contatado; **não usar em clínica real**.

## Matriz de execução
| Frente | Foco e próximo aceite |
|---|---|
| 1 Motor de agenda | Prioridade de dia/horário; revalidar antes da confirmação; cascata sem dupla contagem |
| 2 Meta/Google | Credenciais por clínica, webhook verificado, OAuth mínimo, dois cliques e compensações |
| 3 Segurança | LGPD, separação de tenants, backup restaurado e nove gates técnicos |
| 4 Cobrança | Franquia mensal por clínica de pessoas únicas atendidas; custo real e excedente previsível |
| 5 Captação | Prospecção B2B consentida, diagnóstico por volume e dor real, pilotos com dados fictícios |
| 6 Atendimento | Enquetes por preferência, confirmação separada e opção de suporte humano |
| 7 Painel | KPIs agregados; briefing restrito a motivo, primeira/retorno e exames |
| 8 Testes | 1.364 testes executados localmente em grupos; adicionar CI controlado e E2E de provedores |
| 9 Comercial | Testes de disposição de pagamento e termos transparentes; nenhum preço aprovado |
| 10 Escala | Persistência multi-clínica, idempotência externa, monitoramento, rollback e disaster recovery |

## Regras comerciais e de segurança
- Uma assinatura por clínica, **não por profissional**; múltiplas mensagens da mesma pessoa no mesmo mês contam uma unidade faturável apenas quando houve resposta de serviço **efetivamente entregue** e autenticamente vinculada.
- Conferir disponibilidade, perguntar preferência na mesma mensagem; prioridade por dia => horários clicáveis daquele dia; prioridade por horário => dias clicáveis com aquele horário.
- Briefing tem **somente 3 itens**: motivo, primeira consulta ou retorno, e exames (se possui e quais). Cadastro e histórico vão para outras abas.
- Uma escolha por botão não confirma sozinho; segundo clique expresso, revalidar e registrar com idempotência.
- Em falhas ambíguas, **não reenviar cegamente** nem afirmar confirmação externa não comprovada.

## Próxima ação necessária (trabalho externo)
1. Comparar árvore de `main` com pacote ZIP atualizado de 1.364 testes, preservando ambos.
2. Criar branch importação de arquivos divergentes, sem apagar módulos funcionais.
3. Executar CI e checar segredos. Revisar PR antes de atualizar `main`.
4. Depois, configurar servidor de testes Meta/Google e hospedar demo isolado, sempre com autorização para acessos e escrita.

**Status:** offline em evolução. Evidência de testes não equivale à implantação comercial.
