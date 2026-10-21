# NEXUS — Relatório técnico: integridade e retentativas

Data: 20/10/2026.

## Entrega

Foi implementada uma camada adicional de proteção no protótipo local, preservando a simulação de cascatas e a fila transacional existentes.

- Retentativas limitadas, com intervalo exponencial, agendamento persistido no SQLite e quarentena automática (`dead_letter`).
- Continuidade após reinício de processo sem reclamar uma mensagem antes do prazo.
- Migração incremental de tabelas existentes da versão anterior, sem reinstalar o banco.
- Diagnóstico privativo da integridade dos agendamentos e da fila, sem expor identificadores pessoais.
- Bloqueio de novas confirmações locais enquanto forem identificadas inconsistências, com rollback seguro.
- API local de diagnóstico restrita a papéis autorizados.

**Verificação desta entrega: 798 testes aprovados (231 históricos e 567 atuais).**

## Provas locais

Executar `python run_tests.py` para reproduzir todos os testes e `python demo_guardrails.py --directory <diretório_vazio>` para reproduzir a falha controlada. O arquivo `RESULTADO_GUARDRAILS_TESTES.txt` documenta as contagens desta execução.

O cenário controlado confirmou: espera após falha de entrega, reinício, confirmação simulada de handoff, detecção de dupla ocupação e bloqueio de uma nova confirmação. Não houve envio real nem escrita em Google Agenda.

## Limites não solucionados

1. Mecanismo com dados fictícios, executado apenas localmente; nenhum worker real integrado.
2. Uma confirmação local não confirma compromisso externo, pois não há escrita protegida Google.
3. A política de retentativas é **opt-in** para manter compatibilidade com o protótipo anterior; configuração obrigatória para um futuro worker real.
4. Não há garantias de processamento exatamente uma vez em provedores externos sem suporte de idempotência.
5. Não existe hospedagem autenticada em HTTPS nem validação LGPD para pacientes reais.
6. O diagnóstico é uma verificação do SQLite local, não substitui auditoria de produção nem comparação com o calendário externo.

## Trabalho prioritário ainda necessário

Unificar a integração real dos calendários em ambiente de testes, adicionar criação/alteração com concorrência protegida e reconciliação externa, conectar um canal oficial de mensagens e seus controles, configurar hospedagem/segurança, fazer bateria de testes de ponta a ponta com dados fictícios e obter autorização antes de qualquer piloto real.
