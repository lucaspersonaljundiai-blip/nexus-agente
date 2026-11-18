# Regras verificáveis de atendimento, enquetes e briefing

## Conversa de agendamento

- Ao demonstrar interesse em marcar, o bot consulta a disponibilidade atual **antes de mencionar vagas**.
- Na mesma frase que anuncia essa conferência, pergunta: "Consultei os horários disponíveis. Você prefere algum dia ou algum horário específico?" Opções clicáveis: **Tenho um dia em mente**, **Prefiro um horário**, **Qualquer um**.
- Preferência de **dia**: escolha dia; em seguida listar numa enquete **somente horários livres desse dia**.
- Preferência de **horário**: escolha faixa/horário; em seguida listar **somente dias com esse horário disponível**.
- Sem preferência: listar 3 a 5 opções reais que respeitem duração, profissional, sala, unidade e antecedência. Para WhatsApp, observar limitações reais de tipos/quantidade de botões/listas vigentes no provedor.
- Se nenhuma opção existir: não inventar horário; oferecer aviso de disponibilidade/lista de espera consentida ou contato humano.
- Clique 1: seleção provisória; apresentar resumo de serviço/horário/unidade e solicitar **Confirmar** ou **Escolher outro**. Clique 2: reserva revalidada e confirmação segura.
- Remarcação/antecipação exige fluxo distinto de novo agendamento e nunca conta mudança como nova consulta.

## Conversa com o profissional

Usar enquetes por intenção frequente: **Ver briefing**, **Ver agenda**, **Revisar pendências**, **Pausar atendimento**, **Abrir histórico**. Consultas à agenda e ações arriscadas possuem níveis de permissão distintos; atos destrutivos pedem confirmação específica, sem botões que possam atingir outra clínica.

## Briefing — separação estrita

O cartão resumido ao profissional possui **exatamente** estas três informações:

1. **Motivo da consulta**: texto mínimo informado pela pessoa, sem diagnóstico inferido.
2. **Primeira consulta ou retorno**: marcador objetivo, ou 'não informado'.
3. **Exames**: se possui e, em caso afirmativo, quais; se não informado, explicitar isso sem completar por suposição.

Cadastro, contato, históricos anteriores, observações, identidade, endereço e outros dados existem **apenas** nas abas próprias, com permissão. Jamais mesclar esses campos no briefing.

## V8 — demonstração do briefing para o médico

No próximo teste, mostrar a Lucas o cartão que o médico verá 10 minutos antes da consulta. Usar a mesma consulta fictícia que o paciente acabou de agendar e que o médico já aprovou. A demonstração acontece depois do aceite, quando o profissional vai se preparar para o atendimento.

**Prévia com respostas fictícias**

| Campo | O que o médico vê |
| --- | --- |
| Motivo da consulta | Clareamento |
| Tipo de consulta | Retorno |
| Exames que o paciente pretende trazer | Escaneamento digital |

Conferir as três linhas com as últimas respostas confirmadas pelo paciente. Se ele trocou uma escolha, a versão final deve aparecer no cartão. Abrir a visão do médico e mostrar o resultado a Lucas. Registrar a entrega no WhatsApp quando ela for observada no teste.

## Cenários de verificação

- Preferência horário 14:00, terça ocupada mas quarta livre → oferecer **quarta**, não terça.
- Preferência quarta, apenas 09:30 e 16:30 livres → oferecer **09:30 e 16:30**, não outros horários.
- Outra pessoa escolhe a vaga entre exibição e confirmação → negar clique, reconsultar e criar nova enquete.
- Primeiro clique sem segundo clique → não criar evento.
- Repetição do segundo clique → não duplicar evento.
- Paciente sem exames → briefing limitado a motivo, modalidade, 'não possui exames'; sem vazar dados do cadastro.
- Pessoa sem resposta ou sem preferência → usar fallback respeitoso e opção de equipe humana.
