# Spec: aviso de entrega sem atendimento dono

- Status: rascunho
- Aprovada por / data: pendente (Lucas)

## Contexto
O receptor multipaciente responde 503 `NOT_COMMITTED` a todo aviso de entrega (sent/delivered/read/failed)
que não pertence a nenhum atendimento. A Meta reenvia, e o log se repete (visto desde 16/12/2026 nos logs).

## Comportamento esperado
- Aviso sem dono com menos de 1 h: continua 503 (o recibo pode ainda não ter sido gravado).
- Aviso sem dono com 1 h ou mais: 200 `EVENT_DROPPED`, log `V8_MULTI_STATUS_ORPHAN_DROPPED`, nada é gravado.
- Aviso com dono, de qualquer idade: gravado como antes.

## Fora de escopo (o que NÃO pode mudar)
Mensagens de paciente, assinatura da Meta, fila de número novo, sessão BOOKED, banco e flags.

## Riscos
Um aviso descartado não volta. Se um recibo for gravado mais de 1 h depois do evento, esse aviso se perde.
A idade vem do horário do evento informado pela Meta.

## Critérios de aceite
- [x] sem dono e recente: `NOT_COMMITTED`
- [x] sem dono e antigo: descartado, nada gravado, HTTP 200
- [x] antigo com dono: gravado

## Plano de teste
`tests/test_v8_multi_status_orphan.py` e `tests/test_v8_session_wsgi.py` (sem banco, dados fictícios).

## Plano de rollback
Redeploy do SHA anterior.
