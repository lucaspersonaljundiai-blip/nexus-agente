# NEXUS — fila transacional de propostas e retomada após falhas

**Escopo:** módulo operacional LOCAL, sem mensagens externas e sem Google Agenda real. Todas as demonstrações e testes são fictícios. A entrega atual possui `cascade_outbox.py`, rotas autenticadas no servidor loopback, recuperação de tentativa por lease e exemplos de falha. **Não é uma integração WhatsApp e não é adequado à operação com pacientes reais.**

## Por que foi construído

Na versão anterior, a oferta de antecipação permanecia salva no SQLite, mas sua preparação era retornada apenas na resposta imediata da API. Se o processo caísse entre preparar e encaminhar uma oferta, poderia não haver um mecanismo confiável de retomada da entrega. Agora cada **nova oferta de cascata** gera uma linha única na fila (`cascade_outbox`), no mesmo commit que o estado da agenda.

Estados: `queued` (pronta para ser retirada), `leased` (reservada por um worker com token temporário), `handed_off` (o worker registrou que o transporte aceitou o pedido) e `obsolete` (a oferta ficou inválida antes de seu encaminhamento). Nenhum desses estados, por si só, comprova que um paciente recebeu ou leu uma mensagem. Nenhum envio é implementado neste pacote.

A clínica é parte da chave primária, e as operações usam o lock transacional de SQLite do `DurableAgenda`. Os leases expiram e podem ser reemitidos; tokens antigos perdem a validade. O `offer_id` é a chave de idempotência sugerida ao futuro provedor de mensagens. **Sem idempotência real no provedor, uma falha após a aceitação remota e antes de registrar a confirmação local pode produzir um envio repetido.** Portanto, não prometer entrega exatamente uma vez. Os retries são *at least once* até um handoff válido.

## API local / operadora autenticada

Rotas POST, somente em `127.0.0.1`, com credencial de operador/admin e dados fictícios:

| Rota | Corpo JSON | Retorno |
| --- | --- | --- |
| `/api/outbox_status` | `{}` | Quantidade de ofertas por estado da clínica |
| `/api/outbox_claim` | `{"max_items":10,"lease_seconds":120}` | Até 10 registros, `offer_id`, `patient_token` fictício, opções, token e prazo do lease |
| `/api/outbox_release` | `{"offer_id":"oferta-1","claim_token":"..."}` | Reabre a proposta caso o transporte falhe antes da aceitação |
| `/api/outbox_ack` | `{"offer_id":"oferta-1","claim_token":"..."}` | Anota handoff apenas sob ACK de transporte externo simulado; **não envio nem entrega** |

O painel público/WhatsApp não deve receber tokens de lease, nem o paciente deve usar essas rotas. O identificador pseudonimizado não é número de telefone e **não** permite contato. Não use essas rotas em servidores acessíveis pela internet sem autenticação de serviço adequada, HTTPS, isolamento, limite de acesso, proteção LGPD, logs auditáveis e gestão de segredos.

## Revalidação e prevenção de duplicidade

- Ofertas vencidas, canceladas, recusadas, sem consentimento ou sem vínculo com vaga de cascata são marcadas obsoletas, e leases são invalidados.
- Alterações de agenda, preferências, agendamento original ou snapshots de vaga invalidam opções antigas antes de nova distribuição.
- Se uma enquete já tiver sido criada no fluxo interativo para o paciente, a cascata pode utilizá-la, mas **não adiciona outra mensagem não solicitada** à fila.
- Os registros de ofertas criadas pela cascata na versão anterior são restaurados no primeiro acesso; nenhum envio acontece durante a migração. Antes de ligar um transporte real, auditar as filas migradas e descartar handoffs não confirmados, se necessário.
- Uma oferta pode conter várias opções; o conector final deve cumprir os limites, consentimento e janela de envio do canal escolhido. **O envio e a resposta do WhatsApp ainda não foram construídos.**

## Testes e demonstração

```bash
python run_tests.py
python demo_outbox_recovery.py --directory ./pasta_nova_simulacao
```

O segundo comando reproduz uma falha antes de entregar a um provedor fictício, uma segunda tentativa aceita cujo ACK se perde, reinicialização do motor, nova tentativa idempotente e handoff anotado. Ele comprova apenas a robustez **da simulação local**, não do WhatsApp.

**Próximos passos necessários ao Work:** configurar autorização e ambiente isolado; escolher e habilitar API de mensagens, criar transporte idempotente com webhook assinado e opt-out; escrever integração com a agenda de testes somente após autorização, versionamento e compensação para falhas; hospedar com proteção de dados. Sem esses passos, não há bot autônomo em produção.
