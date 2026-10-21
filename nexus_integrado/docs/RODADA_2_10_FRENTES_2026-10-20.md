# NEXUS — 10 frentes, rodada 2 — 20/10/2026

## Fonte e alcance

Base: `Assistente_NEXUS_10_Frentes_1364_Testes_2026-10-20.zip` preservada. A presente rodada é **exclusivamente offline**. Não cria agenda real, não envia mensagens Meta, não cobra clientes, não implanta servidores e não pesquisa/converte clientes reais.

## Entregas por frente

| Frente | Entrega concreta | Evidência/limite |
|---|---|---|
| 1. Motor de agenda | Separação explícita entre escolher opção e confirmar; navegação nunca agenda | `channel_presentation.py`, testes; agenda principal inalterada |
| 2. Meta e Google | Verificação HMAC do corpo **bruto** antes do parse e roteamento por clínica. Modelo de botões/lista <= 3/10 | `integration_envelope.py`, sem rede/OAuth |
| 3. Segurança | Bloqueio de assinaturas inválidas, cross-tenant em lote, escolha fora do menu e IDs de navegação reservados | Testes negativos; não supre LGPD de produção |
| 4. Cobrança | Limite financeiro conservador de custo variável e alerta de revisão humana | `cost_guardrails.py`; não altera franquia/plano e não emite fatura |
| 5. Captação | Funil B2B com autorização explícita, diagnósticos antes de piloto e transições auditáveis | `lead_pipeline.py`; zero prospecções externas |
| 6. Conversas | Menus paginados em páginas de 8 escolhas + até 2 navegações, fallback list e segundo clique obrigatório | `channel_presentation.py`; menus são rascunhos |
| 7. Painel | Whitelist exata de três informações no briefing e proxy de ocupação sem dupla contagem | `briefing_contract.py`, `capacity_value.py`; sem dados reais |
| 8. Testes | Nova suíte de regressão focada e demo reproduzível | `tests/test_ten_fronts_round2.py`, `demo_ten_fronts_round2.py` |
| 9. Estratégia comercial | Política conservadora de teto de custo e etapas de abordagem/diagnóstico/piloto | módulos `cost_guardrails` + `lead_pipeline`; preços ainda hipótese |
| 10. Escalabilidade | Roteamento por clínica, limites de payload/menus/lotes e painel de evidências para 10 frentes | `integration_envelope.py` e `ten_fronts_release.py`; multi-clínica real pendente |

## Regras operacionais obrigatórias

1. **Uma clínica = um contrato**, independentemente de quantos profissionais atendem. Unidade faturável é um paciente único atendido por mês somente após comprovação autenticada da entrega de atendimento elegível; não cobrar por palavra, letra, mensagem ou tentativa.
2. O profissional recebe briefing apenas com: motivo, primeira consulta/retorno, exames (se possui e quais). Não expor dados de cadastro, histórico, contato ou observações nesse cartão. O tipo e os exames podem estar **não informados**, sem inventar respostas.
3. Consultar agenda antes de oferecer. Perguntar se prefere dia ou horário na mesma mensagem. Caso dia: oferecer horas disponíveis desse dia. Caso horário: oferecer dias com aquele horário. Sem vaga: oferecer suporte humano sem inventar opções.
4. A primeira escolha de enquete é provisória e **não** confirma consulta; só aceitar confirmação separada, vinculada e revalidada. A confirmação real continua a depender dos Bridges/WhatsApp e do calendário. Menu paginado não substitui qualquer etapa de autenticação.
5. Antecipações não são consultas novas nem faturamento incremental automático. Não somar recuperação, antecipação e novos encaixes se representam eventos sobrepostos.
6. Falhas ambíguas de provedor exigem reconciliação/revisão, sem reenvio cego.
7. Não inserir nomes, exames, telefones, tokens ou mensagens de pacientes em logs, leads de prospecção ou painéis agregados.

## Restrições de terceiros

Os limites **conservadores** do gerador de menus são 3 reply buttons e 10 itens por lista, com 8 opções úteis por página quando existem páginas seguintes. Validar novamente a versão da API e as regras oficiais da Meta ao integrar. O recebimento do webhook autentica conteúdo, mas NÃO estabelece autenticação clínica do paciente, confiabilidade de entrega, pagamento ou autorização de escrita em agenda.

## Portões para piloto real

- URL HTTPS de testes e persistência com rotas segregadas; segredo em cofre, nunca embutido em pacote ou CI.
- WhatsApp oficial com assinatura, roteamento, consentimento e deduplicação comprovados.
- OAuth Google mínimo por clínica, escrita autorizada separadamente e reconciliação pós-falha.
- Teste E2E fictício completo, desde conversa/enquete/segundo clique até agenda.
- Backup **restaurado em teste**, observabilidade, plano de incidentes e segregação LGPD.
- Validação de custos reais e proposta contratual; piloto aprovado e supervisionado.

## Comandos de teste

```bash
cd nexus_integrado
python -m unittest tests.test_ten_fronts_round2 -q
python demo_ten_fronts_round2.py
python run_tests.py   # ou executar todos os testes em shards sem sobreposição
```

**Critério de estado:** nenhum teste local afirma que os nove portões técnicos para produção estejam comprovados. Sem autorização explícita, **NÃO ativar** ambiente real.
