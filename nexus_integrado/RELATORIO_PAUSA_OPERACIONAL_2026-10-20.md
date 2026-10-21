# Projeto NEXUS — Proteção operacional por clínica

**Data:** 20/10/2026  |  **Escopo:** protótipo LOCAL, dados fictícios.

## Trabalho entregue

- `nexus_adaptacao/operational_safety.py`: novo registro durável de pausa e liberação com histórico sem dados de paciente.
- `nexus_adaptacao/scheduling_service.py`: controles administrativos, diagnóstico disponível durante suspensão e bloqueio de operações novas. Pausa automática em falha de leitura de calendário ou alerta de integridade.
- `nexus_adaptacao/cascade.py`: controle de pausa no interior das transações de oferta, cascata, cancelamento local e entrega simulada.
- `nexus_adaptacao/booking_bridge.py`, `advance_bridge.py`, `cancel_bridge.py`: verificação da suspensão no início de operações protegidas, inclusive antes de chamar o calendário fictício.
- `scheduling_server.py`: rotas locais de consulta, pausa, histórico e reativação com permissões de papel.
- `tests/test_operational_safety.py`: 19 testes novos (persistência, permissões, concorrência, suspensão automática, API e bridges diretas).
- Atualização de um teste de integração existente para exigir que o bloqueio por integridade ocorra **antes** da preparação de uma nova oferta, e não apenas no clique de confirmação.
- `demo_operational_safety.py`: demonstração reproduzível de suspensão manual, persistência após reinício, reativação e suspensão automática em estado inconsistente.
- `README_OPERATIONAL_SAFETY.md`: comandos, regras e limitações de segurança.

## Verificação executada

- Testes históricos: **231/231 aprovados**.
- Testes da versão atual: **894/894 aprovados**.
- Total: **1.125/1.125 aprovados**.
- Demonstração local: operação bloqueada, pausa após reinício preservada, retomada administrativa autorizada e nova pausa por corrupção proposital da agenda; nenhum serviço externo acionado.
- A suíte emite avisos antigos de recursos SQLite; não são erros de teste, mas merecem investigação antes do piloto.

## Pontos não resolvidos — não confundir com implantação

1. O controle não é distribuído: processos externos já em andamento ou serviços que ignoram o banco local não ficam cobertos. É indispensável uma estratégia de *fencing*, telemetria e controles por worker antes do uso real.
2. A reativação depende de revisão humana e integridade local; **não valida novamente o Google Agenda real**, pois não há conexão ativa. Isso precisará ser acrescentado na integração real.
3. Não existe envio de WhatsApp ou alteração de agenda real; as credenciais locais são somente para testes em loopback.
4. Antes de atender clínicas reais: OAuth da aplicação, integração oficial de calendário e WhatsApp, autenticação de produção, testes de segurança, LGPD, monitoramento, backup e recuperação.
5. A base original e as versões anteriores permanecem intactas. Não foi alterado o NÁUTILOS.
