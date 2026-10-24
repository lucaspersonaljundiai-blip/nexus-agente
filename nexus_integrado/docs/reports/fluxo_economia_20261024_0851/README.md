# NEXUS — teste de fluxo local e potencial econômico
Execução original: **24/10/2026, 08h51 BRT**. Publicado por solicitação explícita de Lucas.
Código testado: `bcf5d1d0e13c1d4a8911efb4da2406d6e99eea30` (PR #86).
Este commit acrescenta apenas evidências em pasta exclusiva, preservando os arquivos compartilhados.

## O que foi executado
- Cenário real do repositório `nexus_integrado/pilot_flow_scenario.py`, usando SQLite e provedor de calendário simulado.
- **68/68 regressões selecionadas PASS**, zero falhas/erros/skips, Python 3.12.14, 7,224 s.
- **30 casos sintéticos de cancelamento** no motor local: 18 com aceites e novo paciente da espera, seis recusas e seis silêncios até expiração.
- 38 arquivos materializados conferidos pelos hashes Git, incluindo fixture e testes. Manifesto em `manifesto_fontes.json`.
- O total mensal de 200 agrega **90 reservas iniciais exercitadas nos 30 casos + 110 reservas mantidas somente no cálculo**, sem reexecutar estas 110 no motor.

## Resultado e hipóteses
200 agendamentos/mês; 30 desistências (15%, hipótese de Lucas); 18/30 repostos (60%, hipótese imposta); 12 não repostos.
170 reservas após cancelamentos sem reposição → 188 reservas ao final do cenário.
36 antecipações automáticas **não** são 36 consultas novas: o ganho líquido sobre o cenário sem reposição é 18 reservas.
Cada agendamento antecipado automaticamente no máximo uma vez; até duas antecipações por cadeia; espera compatível prioritária. Recusa e silêncio preservam agendamentos anteriores.

Com valor ilustrativo de R$ 300 recebido por consulta e comparecimento integral: R$ 51.000 → R$ 56.400; diferença **R$ 5.400/mês (+10,6% de faturamento)**.
Aumento de faturamento não equivale a lucro/renda líquida. Descontar custos incrementais e mensalidade.
Se a recepção já repõe 30% dos cancelamentos, a mesma reposição total de 60% com NEXUS daria somente nove atendimentos incrementais, **+5,0%** sobre 179; não atribuir ao aplicativo reposições já obtidas pela clínica.
Para crescimento de 10% sobre base com 15% de perda final, sem reposição prévia, seria necessária recuperação de aproximadamente 56,7% das perdas.

## Limites da evidência
Comportamento dos pacientes foi imposto para exercitar caminhos; não estima aceitação ou eficácia comercial.
Reservas confirmadas não provam comparecimento, pagamento ou receita recebida.
**Não executados:** WhatsApp real, Google Calendar real, PostgreSQL real, notificação real ao doutor, implantação, rotina, contatos ou custos.
Não encerra bloqueios de integração, não promove gates #47 e não comprova eliminação de riscos em produção.
A pesquisa não encontrou média nacional representativa de cancelamento em consultórios privados: os **15% não são estatística nacional**.

## Pesquisa
- [ROBRAC, 2023](https://www.robrac.org.br/seer/index.php/ROBRAC/article/view/1615): 22,6% de não comparecimento em 50.918 consultas; centro regional público do Ceará, 2018–2021; não é média nacional.
- [BMC Oral Health, 2022](https://pubmed.ncbi.nlm.nih.gov/36028829/): 27,7% de 10.391 entrevistados faltaram a pelo menos uma consulta; base nacional PMAQ-CEO 2018. Mede pessoas, não proporção de horários cancelados.
- [Ciência & Saúde Coletiva, 2019](https://www.scielo.br/j/csc/a/WR4pn9drnKB5XFxxDCGgX8c/?lang=en): primeiras consultas pediátricas em Curitiba, 2010–2013; método agrupa faltas, cancelamentos e remarcações; não extrapolar ao consultório privado.

## Arquivos
- `relatorio.html`: relatório completo, fontes, hipóteses e evidências embutidas; baixar/abrir localmente.
- `resultados.json`: registro da execução original, 30 casos, contabilidade, comparação com reposição já existente e cenário detalhado.
- `manifesto_fontes.json`: commit e hashes dos 38 arquivos verificados.
- `reproduzir_fluxo.py`: runner do cenário econômico; única adaptação em relação ao script local original é a resolução da raiz `nexus_integrado` para esta localização no repositório.

## Reprodução
A partir da raiz deste checkout, Python com biblioteca padrão e SQLite:
```bash
cd nexus_integrado
PYTHONPATH=.:tests python -m unittest test_cascade test_pilot_cascade_limits test_pilot_contact_policy_outbox test_pilot_contact_policy_sqlite test_pilot_flow_policy test_pilot_single_slot_cascade -v
python pilot_flow_scenario.py
python docs/reports/fluxo_economia_20261024_0851/reproduzir_fluxo.py
```
O runner gera um novo `economic_flow_results.json` ao lado do script. O `resultados.json` publicado preserva a execução original.
Datas de 2031 nas fixtures são relógio fictício; o horário de execução original está no JSON.
Nenhuma rede é necessária para o ensaio. Não use dados ou agendas de pacientes reais.
