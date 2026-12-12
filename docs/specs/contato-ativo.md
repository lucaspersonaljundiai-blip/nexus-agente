# Spec (RASCUNHO): Lara entra em contato ativo com alunos

## Contexto
Hoje a Lara só responde quem escreve, registra interessados e avisa o dono.
Pedido do dono: contato ativo em dois casos, sem valor de default inventado.

## Gatilhos
1. **Semana inteira sem treinar** (regra do dono): se o aluno tem aulas
   previstas numa semana (qualquer plano, de 1 a 5 vezes por semana) e não
   comparece a nenhuma delas, a Lara entra em contato.
   - Fonte: marcação de presença própria do estúdio (não depende do Next Fit).
   - Atualização: check-in no momento da chegada do aluno, feito pelo próprio
     aluno ou pelo dono. Tempo real, sem lote.
   - Regra de avaliação: só vale depois de fechada a semana (dia e horário de
     fechamento: sexta-feira às 21h), para não contar aula de quem ainda não
     teve chance de fazer check-in.
2. **Pagamento** (regra do dono), com base na data de vencimento de cada
   `ContaReceber` com `Status=Aberto`:
   - **3 dias antes** do vencimento: lembrete;
   - **no dia** do vencimento: aviso;
   - **3 dias depois**, se ainda não pago: cobrança.
   - Aberto: confirmar se o Next Fit devolve a data de vencimento em `ContaReceber`.

## Decisões do dono
- Semana de avaliação: segunda a sexta (sem fim de semana), fecha sexta às 21h.
- Faltas (semana inteira): a Lara envia a mensagem ao aluno sem esperar
  aprovação, e avisa o dono.
- Pagamento: lembrete 3 dias antes, aviso no dia, cobrança 3 dias depois.
  São no máximo 2 tentativas de cobrança. Se o aluno não responder, a Lara avisa o dono.
- Chave geral de envio (desligada por padrão) continua existindo, para o dono poder parar tudo.

## Fora de escopo
- Modelos de mensagem sem aprovação da Meta.
- Dados fora do que o Next Fit já devolve à Lara.

## Riscos
- Mensagem fora da janela de 24h exige modelo aprovado pela Meta.
- LGPD e opt-out: aluno precisa poder recusar.
- Dado de presença pode estar errado: o contato não deve acusar o aluno.

## Critérios de aceite (propostos)
- Com a chave desligada, nenhum envio acontece (teste).
- Com a chave ligada, cada envio tem registro de aprovação do dono.
- Semana com ao menos uma aula e zero presenças gera uma proposta de contato; semana com presença não gera.

## Perguntas abertas
1. Confirmar que `ContaReceber` traz a data de vencimento.
2. Confirmar a categoria dos modelos de mensagem (lembrete, cobrança, falta) junto à Meta.
