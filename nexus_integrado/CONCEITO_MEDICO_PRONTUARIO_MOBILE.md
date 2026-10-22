# NEXUS — experiência do médico e prontuário opcional

## Direção visual e público
O NEXUS deve parecer um aplicativo atual, pensado para profissionais que
trabalham no celular e no WhatsApp. Design mobile-first: painel principal
com agenda, próximos pacientes, lacunas na agenda, notificações discretas e
ações rápidas. Linguagem clara, poucas etapas, cards legíveis e navegação
por abas, sem burocracia desnecessária.

## Separação dos três módulos (regra de produto)
1. **WhatsApp do paciente:** confirmação, cancelamento, encaixe e três
   perguntas administrativas essenciais: motivo, primeira consulta ou
   retorno, exames (sim/não e quais quando houver). Sem prontuário aqui.
2. **Visão do médico:** agenda, compromissos, ficha resumida e briefing de
   três itens; no teste familiar só dados inteiramente fictícios.
3. **Prontuário (opcional):** quadro próprio dentro da ficha do paciente,
   visível somente ao profissional clínico autenticado e autorizado. O médico
   pode manter notas longitudinais sem ser obrigado a escrever uma nota
   para cada agendamento. A recepção não pode editar nem consultar.

## Quadro opcional de prontuário
- Aba **Prontuário** ao lado de Histórico, Consultas e Observações.
- Entradas com data, consulta de origem e autor, sem sobrescrever notas
  anteriores; correções futuras devem preservar versão/trilha de auditoria.
- O médico pode registrar anamnese, evolução, conduta, procedimentos e
  observações, quando aplicável, de acordo com os requisitos de sua profissão.
- É independente do briefing de três perguntas: nem o WhatsApp, nem um
  resumo breve, nem um anúncio podem exibir seu conteúdo.
- As regras exatas do prontuário (incluindo assinatura, guarda, retificação,
  retenção e documentos) precisam de revisão jurídica/regulatória para cada
  especialidade e antes de aceitar pacientes reais.

## Separação de publicidade e privacidade
A versão gratuita pode ter publicidade identificada como patrocinada somente
em áreas administrativas não clínicas. Não usar, consultar, exportar ou
compartilhar dados de prontuário, exames, diagnósticos ou motivos da consulta
para segmentação de anúncios ou avaliação comercial. O agente NEXUS
Patrocínios não tem permissão de acessar fichas ou mensagens de pacientes.

## Prova de conceito atual
- Código no GitHub: `patient_history.py`, `briefing_view.py`,
  `briefing_demo_server.py`, `painel_briefing_local.html`.
- A demonstração de prontuário é **somente local/offline**. Ela ainda não
  está integrada ao WhatsApp dos familiares nem à agenda compartilhada do
  PostgreSQL em produção. Usar exclusivamente pacientes e notas fictícios.
- Antes de uso clínico real: identidade profissional robusta, permissões por
  clínica/profissional/paciente, criptografia, logs auditáveis sem conteúdo
  sensível, trilha de alterações, backups, retenção, consentimento ou outra
  base legal aplicável, validação regulatória e avaliação LGPD.
- O teste dos 4 familiares + médico e a janela de 5 minutos continuam sendo
  prioridade. Prontuário é opcional e não deve atrasar essa demonstração.

## Fluxo do piloto familiar
- Quatro familiares cadastram consentimento; um quinto número representa
  o médico. O operador escolhe o dia/hora do desafio; a agenda fictícia
  abre por 5 minutos e encerra no relógio do banco.
- O médico pode consultar horários, quem confirmou e os três itens do briefing
  simulado. Prontuário fictício, se demonstrado, será um painel privado
  separado; ele não será compartilhado em mensagens do WhatsApp.
- Depois do desafio, o operador recebe relatório de agendamentos e relatório
  técnico baseado nos eventos realmente observados, incluindo lacunas
  explícitas de monitoramento (ex. atraso e entrega não confirmada).
