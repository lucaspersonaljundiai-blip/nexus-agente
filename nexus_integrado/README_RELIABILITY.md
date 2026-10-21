# Assistente NEXUS — verificação de segurança local e retentativas controladas

**Versão:** protótipo local de 20/10/2026. **Não está conectado ao WhatsApp nem ao Google Agenda real. Não atende pacientes reais.**

## Novidades em relação à fila resiliente de 773 testes

1. `nexus_adaptacao/cascade_outbox.py`: `OutboxRetryPolicy` com tentativas limitadas, espera exponencial e estado `dead_letter`. Em caso de falha explícita (`outbox_release`) ou perda do lease, um worker só volta a reivindicar o envio após `next_attempt_at`. O prazo é guardado em UTC no SQLite; a leitura respeita horários com fuso diferente.
2. Atualização *aditiva* do SQLite: o campo `next_attempt_at` é acrescentado automaticamente sem apagar linhas antigas, consentimentos, ofertas, agendamentos nem leases.
3. `nexus_adaptacao/integrity.py`: verificação agregada de integridade local de uma clínica. Detecta, entre outros, múltiplos agendamentos ativos para um paciente, duas reservas na mesma vaga, sobreposição de horários de profissional, vagas ocupadas marcadas como bloqueadas, referências inválidas, ofertas órfãs e leases inconsistentes.
4. `CascadeEngine.respond()` recusa, com erro apropriado, uma **nova confirmação** se o estado local já apresenta inconsistências. A transação é revertida. Recusas ainda são permitidas para não impedir recuperação. Não é uma trava no Google Agenda; a confirmação local não garante reserva externa.
5. Endpoint local autenticado `POST /api/integrity` com `{}`; exige `operator` ou `clinic_admin` e entrega somente **códigos e contagens**, sem informações clínicas ou dados de pacientes. O servidor permanece exclusivamente em loopback.
6. `demo_guardrails.py`: demonstração offline de retentativa, reinicialização, simulação de corrupção e bloqueio da confirmação; nunca envia mensagens ou grava compromissos externos.

## Política de retentativa (opt-in, por compatibilidade)

A API e os motores antigos mantêm a política de retentativa imediata enquanto não for definido um limite explícito, preservando a compatibilidade dos testes/fluxos prévios. **Não conectar worker de envio externo antes de ativar uma política limitada.** Exemplo de configuração (sem credenciais ou envio):

```python
from nexus_adaptacao.cascade_outbox import OutboxRetryPolicy
from nexus_adaptacao.scheduling_service import SchedulingService

policy = OutboxRetryPolicy(max_attempts=4, base_delay_seconds=15, max_delay_seconds=120)
service = SchedulingService('/caminho/privado/nexus.sqlite', refresh, retry_policy=policy)
```

A primeira falha só poderá gerar nova reivindicação após 15 segundos, a seguinte após 30 segundos, depois 60 segundos e assim por diante até o teto. Ao atingir o limite de tentativas, a oferta entra em `dead_letter` e não é reivindicada novamente automaticamente. O status permanece para análise da equipe. Não reativar automaticamente um registro em quarentena.

**Limite fundamental:** um provedor externo pode ter recebido a requisição antes de ocorrer uma falha de rede ou de confirmação local. O NEXUS continua exigindo **idempotência real no provedor**, usando `offer_id` como chave. Nenhuma garantia de exatamente uma entrega é dada aqui. Um lease antigo perde validade após expirar.

## Verificar localmente

No diretório `nexus_integrado`:

```bash
python run_tests.py
python demo_guardrails.py --directory ./guardrails_ficticios_novos
```

O relatório de teste enumera separadamente a suíte histórica e a atual. O arquivo `demo_guardrails.py` precisa receber um diretório novo, pois o SQLite não é sobrescrito deliberadamente.

## Próxima prioridade técnica — Work

Antes de qualquer uso real: auditar a versão histórica, manter a política de retry configurada e rejeitar workers antigos na mesma base; integrar OAuth somente à agenda separada de testes; adotar controle de concorrência/ETag e reserva transacional/compensação; implementar transporte oficial com identidade autenticada, consentimento, webhooks assinados, limites de envio, opt-out, chaves idempotentes e observabilidade; estabelecer autenticação, autorização, LGPD, criptografia, retenção, backups e testes de desastre. Somente então avaliar piloto com dados reais.

**Este pacote não afirma 24 horas de execução contínua nem atendimento autônomo real.**
