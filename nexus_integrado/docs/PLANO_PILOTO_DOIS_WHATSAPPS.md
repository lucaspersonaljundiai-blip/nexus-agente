# NEXUS — Ensaio final com dois WhatsApps de teste (clínica fictícia)

**Estado em 22/10/2026:** planejamento e motor OFFLINE; teste real de dois números **ainda não ativado**.

## Objetivo do teste

Convidar duas pessoas de confiança — dois testadores voluntários usando seus próprios
WhatsApps — para simular atendimento de uma clínica odontológica inventada, sem nomes,
dados clínicos, contratos, pagamentos ou consultas verdadeiras.

O teste bem-sucedido deve demonstrar:
1. O webhook recebe mensagens assinadas dos **dois** contatos de teste autorizados, cada
   um vinculado a uma sessão isolada.
2. O NEXUS pergunta somente: **motivo da consulta**, **primeira consulta ou retorno**
   e **exames (quais)**. Usar exclusivamente motivos e exames **fictícios**.
3. Cada participante recebe opções de vagas da **agenda de demonstração**, nunca da
   agenda de uma clínica real.
4. Escolher o número da opção não reserva a vaga; a confirmação é separada.
5. Se ambos escolherem a mesma vaga, somente a primeira confirmação válida é aceita;
   a segunda deve ser informada e receber alternativas.
6. Duplicações/reentregas de webhook não provocam duas confirmações nem duas respostas.
7. Pedidos **HUMANO** e **PARAR** funcionam; o administrador consegue identificar um
   erro pelo código, receber alerta e preparar uma resposta para aprovação.
8. O canal demonstra chegada das respostas aos dois aparelhos, com checagem do
   recebimento e logs de eventos sem guardar dados pessoais em registros públicos.

## Condições obrigatórias antes de um teste REAL pelo WhatsApp

- Concluir e revisar a versão do motor que usa **PostgreSQL transacional** por clínica,
  sessão e mensagem, incluindo unicidade de vaga e idempotência persistente.
  O modelo em memória **não** é adequado para múltiplos processos ou reinícios.
- Isolar uma **clínica fictícia** e seus slots em uma tabela de demonstração distinta
  das agendas de produção. Sem API Google Calendar real nem faturamento.
- Inscrever cada número de destinatário como testador autorizado no próprio painel
  Meta Developers e registrar consentimento explícito. Não transmitir números
  pessoais, acesso, segredos ou chaves nesta conversa nem em commits Git.
- Habilitar somente o **número de teste oficial** e os dois testadores autorizados,
  após verificar limitações e possíveis cobranças do provedor.
- Definir uma janela de ensaio, limites de mensagens e botão de interrupção.
  O agente administrativo não pode encaminhar dados de um testador ao outro.
- Fazer revisão humana da configuração e obter autorização do proprietário para
  liberar temporariamente o atendimento *fictício*.
- Reverter os controles de envio ao terminar; auditar que **nenhuma** consulta real
  foi inserida nem enviada para profissionais de uma clínica verdadeira.

## Roteiro de uso

1. Testador A inicia com `NEXUS DEMO`.
2. Testador B inicia com `NEXUS DEMO` em seu próprio WhatsApp.
3. Cada um responde com motivo **fictício**, 1/2 para primeira/retorno, e
   a pergunta sobre exames sem fornecer dados pessoais reais.
4. Cada um escolhe a opção `1`. Os dois respondem `CONFIRMAR`.
5. O primeiro aceite ocupa o slot fictício; o segundo deve oferecer outro.
6. O segundo escolhe o próximo slot e confirma.
7. Um deles testa `HUMANO` numa nova sessão de demonstração e o administrador
   recebe apenas um código de atendimento pendente, não informações clínicas.
8. Conferir em ambos os celulares as mensagens esperadas e o resumo de execução.

## Implantação em frentes

**A — Conversa:** `whatsapp_briefing_lab.py` + `meta_briefing_preview_bridge.py`;
roteiro de três itens, parsing assinado em prévia offline.

**B — Reserva fictícia:** `two_tester_booking_lab.py`; estado local isolado,
conflito entre dois testes, reenvio idempotente (somente no mesmo processo).

**C — Admin:** `admin_agent.py`; triagem por código, relatório e rascunho
de atendimento para aprovação. O acompanhamento periódico atual observa
somente a disponibilidade do webhook e falhas visíveis; não verifica toda a clínica.

**D — Integração externa pendente:** ingressos múltiplos pelo Meta, transações
PostgreSQL, autorização, envio limitado, observabilidade dos dois testadores,
auditoria e desligamento. Não existe no código atual desse plano.

## Critérios de encerramento

O teste só será chamado de **aprovado** quando os dois aparelhos tiverem
recebido os retornos corretos e o armazenamento e os conflitos de agenda
fictícia forem verificados por evidências. Log `HTTP 200` isolado não é prova
de mensagem entregue ao celular. Ações do admin sobre clientes devem ser
solicitadas/autorizadas e registradas antes do envio.
