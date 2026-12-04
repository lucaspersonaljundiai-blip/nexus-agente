# V8 — Matriz de recuperação de operações compostas

Escopo: revisão de engenharia do PR 332; PostgreSQL descartável, Meta/Google simulados. Nenhuma autorização operacional é renovada por recuperação.

| Ponto de interrupção | Prova necessária | Comportamento | Estado de validação |
|---|---|---|---|
| Ingresso confirmado, resposta HTTP perdida | Envelope assinado e recibo imutável | Deduplicação por ID e escopo | Aprovado na base de 143 testes |
| Mailbox inicial encaminhada, resultado local perdido | Recibo exato na caixa de atendimento | Reconciliação sem novo efeito | Aprovado |
| Falha conhecida antes de inserir mensagem inicial | Intake intacto, primeiro evento exato, nenhum outbox, autorização vigente | Inserção local atômica | Aprovado |
| DLQ sem recibo, etapa alterada ou autorização expirada | Evidência insuficiente | Revisão, sem replay automático | Parcial; não prometer recuperação |
| Claim V8/epoch anterior ao CREATE | Journal local, status V6, autoridade | Manter bloqueio em caso de lacuna | Pendente: classificar todas as lacunas |
| CREATE incerto, readback GET exato | Evento determinístico, intenção, identidade, STOP | Reconciliação positiva | Aprovado |
| CREATE incerto, GET 404 ou acesso negado | Ausência não exclui CREATE tardio | Não liberar horário | Aprovado como proteção; item 10 pendente |
| V6 confirmado, V8 claim ainda incompleto | Recibo V6 exato, epoch EXECUTE_ATTEMPTED, nenhuma lease ativa ou outro run aberto; STOP e GET positivo | Retomar cleanup e reconciliação sem CREATE | Aprovado em 47328658778; outros pontos de corte ainda pendentes |
| V8 BOOKED e STOP comprovado, journal final ausente | Recibo V6/V8 exato, fence CLOSED, nenhuma lease ativa | Completar somente journal | Aprovado em 47326145503 |
| Reserva confirmada, mensagem ainda PLANNED | Plano imutável e janela válida | Envio normal sob claim único | Aprovado no agendamento da retomada |
| Meta aceitou, COMMIT do recibo confirmado mas ACK local perdido | Mesmo ID, plano, tentativa e recibo persistido | Releitura; nenhuma nova chamada externa | Aprovado em 47328658778 |
| Meta aceitou e resposta exata ainda em memória, COMMIT não persistiu | Mesmo claim ATTEMPTED e recibo autêntico já recebido | Uma conclusão CAS local, releitura, sem novo POST | Aprovado em 47328658778 |
| Meta aceitou, processo morreu antes de persistir recibo | Sem ID confiável e correlação durável, não há prova | HOLD, sem resend | Proteção aprovada em 47328658778; correlação externa pendente |
| Oito workers tentando recuperar confirmação | Mesmo leader lock e recibo | Uma única chamada já efetuada | Novo teste, ainda em validação |
| Exceção não classificada | Journal privado de revisão | Bloqueio persistente, outros pacientes prosseguem | Aprovado |
| PATCH incerto | Readback exato do evento próprio | Reconciliação sem repetir PATCH | Aprovado no gate nativo 47328658916; tick automático ainda retorna UNKNOWN_REQUIRES_REVIEW |
| DELETE incerto | Ausência do evento não prova autoria nem efeito | Manter pendente, sem segundo DELETE ou liberação | Proteção aprovada no gate nativo 47328658916 |
| Áudio aceito, ACK local perdido | Recibo e tentativa de mídia exatos | Bloquear repetição de áudio | Recuperação local de ACK ainda não equivalente ao texto |

Última base integralmente aprovada: commit 81af77eaa144f76c6bd47b73094614f86d85628d, 148 testes, 65 subtestes, 8/8 workflows, 1 aviso, run 47328658778. Gate nativo separado: 20/20 testes no PostgreSQL descartável, run 47328658916, sem chamadas reais. Não confundir aprovação da proteção contra duplicação com recuperação de toda operação. A falha anterior de expiração foi corrigida e passou na nova bateria. Sem merge/deploy.
