# Painel por clínica — indicadores, definição e privacidade

**Visão gestor:** vagas ofertáveis, vagas ocupadas, cancelamentos detectados, cancelamentos recuperados, ofertas entregues, enquetes aceitas, novas consultas efetivamente adicionadas, consultas antecipadas, alertas para intervenção e franquia de pacientes atendidos.

**Visão profissional:** agenda de seu escopo, solicitações prioritárias, resumo de 3 campos e ação de pausa autorizada. Informações clínicas e contatos fora do briefing em telas com permissões próprias.

**Visão administrador NEXUS:** saúde do sistema por tenant, falhas de OAuth/Meta, idade de snapshots, fila de inconsistências e alertas de consumo. Dados sensíveis nunca em métricas globais; painéis cruzados apenas agregados e com limiar de privacidade.

## Métricas rigorosas

- Ocupação: `slots_ocupados / slots_disponíveis × 100`. Não inventar taxa com denominador zero.
- Reposição de cancelamentos: `cancelamentos_repostos / cancelamentos_totais × 100`.
- Conversão de enquete: `ofertas_aceitas / ofertas_entregues × 100`.
- Ganho incremental: **somente novos agendamentos que surgiram devido ao preenchimento**, nunca antecipações de compromissos existentes.
- Interrupções ao profissional: ocorrências de exceção que exigiram ação humana; não medir consultas como incidentes.
- Uso contratado: pessoas únicas que receberam resposta de serviço autenticada no mês da clínica; não usuários da agenda, não profissionais nem mensagens.

O novo módulo `aggregate_metrics.py` valida agregados e retorna taxas com marcação explícita `source=operator_supplied_aggregates`. Não é conectado a telemetria real, então não é prova de produtividade ou receita.

## Acessibilidade

Enquetes devem ser clicáveis e navegáveis por tecnologias assistivas conforme capacidade dos canais, com fallback em texto claro. Evitar depender de cor para estados críticos. Usuário pode pedir agente humano.
