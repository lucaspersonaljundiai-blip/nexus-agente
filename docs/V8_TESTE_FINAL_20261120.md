# NEXUS — preparação do teste final de texto

## Pedido e limite da rodada

Lucas pediu para finalizar um novo teste, deixar o programa pronto para uso real
e tratar esta rodada como a validação final antes do aplicativo real. A autorização
vigente permite implementar, testar e publicar na infraestrutura existente.

Esta entrega prepara **um novo atendimento independente**, no mesmo número solo,
com a mesma imagem original da NIA e a agenda isolada **NEXUS — Testes**. A liberação
para pacientes reais, outra clínica, outra linha ou outro profissional não é
inferida dessa configuração de teste. Nenhum novo serviço pago é criado.

## Mudança implementada

- Novo intake vazio, com identidade e prazo próprios, iniciado por mensagem real
  assinada do WhatsApp. Nenhuma resposta ou aprovação anterior é copiada.
- Perguntas, revisões e resumo final usam botões `NXS8I` e a imagem original.
  O teste informa explicitamente que o atendimento desta rodada será por texto.
- Cada ação exige o recibo aceito do prompt exato, contexto do WhatsApp, vínculo,
  revisão, etapa, HMAC e validade. Mensagens comuns não confirmam escolhas.
- Avisos de entrega, texto sem ação e botões antigos são consumidos sem alterar
  a revisão do prompt ainda aberto. Um reinício não repete mensagens aceitas.
- Tentativas sem resultado conhecido permanecem bloqueadas para reconciliação;
  não há reenvio automático de uma mensagem incerta.
- A promoção para a sessão de agenda revalida os envelopes, recibos e transições
  do intake. Só ocorre após confirmação real do resumo final.
- A sessão nova começa em `NEEDS_OFFER`, sem horários, seleção, confirmações ou
  reserva anteriores. Continua pelo coordenador V8 já existente.
- A reserva continua exigindo três eventos novos e distintos: seleção do horário,
  confirmação do paciente e aprovação no papel **Profissional — teste**.
- Callbacks atrasados permanecem associados ao atendimento que enviou a mensagem.
- A extensão de banco preserva a origem legada e registra a nova origem
  `FRESH_INTAKE` sem modificar o agendamento concluído.

## Autoridade e implantação

A nova execução depende de `NEXUS_V8_FRESH_INTAKE_ENABLED=YES` no worker e no
receptor, de uma preparação explícita e da identidade exata já autorizada.
Publicar o código com a opção ausente mantém o comportamento anterior.

O receptor continua podendo ler os estados/recibos e inserir apenas os envelopes
brutos. Não ganha permissão para avançar etapas, enviar mensagens, emitir
consentimento administrativo ou criar reservas.

A renovação administrativa usa um plano limitado a 24 horas, ligado à revisão,
validade e conteúdo cifrado reais da política V6. O pedido humano atual e a
revisão técnica do agente são registrados separadamente. A revisão técnica não
é apresentada como outra aprovação humana. O procedimento altera somente a
validade, exige CAS e grava auditoria imutável na mesma transação. Não altera
tokens OAuth, credenciais, destinatários, escopos ou os sinalizadores fechados de
CREATE/refresh/cancel/reschedule. As janelas curtas originais continuam exigidas
para efeitos na agenda.

## Evidência anterior à implantação

Leitura somente em 20/11/2026 às 08:20:11 de Brasília
(`2026-11-20T11:20:11.756481Z`):

- Código em execução: `bfab8468fa2615976a70b9ea175cb40872a02731`.
- Nova opção de intake: desativada.
- Sessão anterior: `v8s-solo-20261119-a`, `BOOKED`, revisão 12.
- Oito mensagens anteriores aceitas.
- Hash da prova anterior, incluindo estado e reserva:
  `3bbd294e268da998c44f1db0b9fb1429bae4414a3e1e60dbdbebd1ab8d4180b9`.
- Política: revisão 84, validade encerrada em
  `2026-11-20T00:58:25.917634Z`, todos os efeitos fechados,
  sem pausa e sem revogação.
- Essa leitura não gravou dados e não fez chamadas a Meta ou Google.

## Validação local desta alteração

213 testes locais passaram na bateria que reúne protocolo, coordenador, ingresso,
transporte, ACL, renovação administrativa e regressões do fluxo V8 existente.
Mais 17 testes puros e com portas simuladas do novo armazenamento passaram.
Total dessa seleção: **230 testes locais aprovados**.

Um caso integrado percorre o intake completo e, após a promoção, executa
SELECT → CONFIRM → APPROVE pelo coordenador de agenda real com provedores
simulados. Termina `BOOKED` uma única vez, inclusive após clique duplicado e
reconstrução dos coordenadores. Isso é validação de código, não um envio real.

Sete casos de PostgreSQL do intake e quatro da renovação estão preparados para
o banco descartável já existente `v7_disposable`. Eles devem rodar em processos
separados, com conferência das identidades owner/runtime antes dos fixtures.
No primeiro checkpoint, ainda não tinham sido executados no ambiente remoto.

### Primeira execução remota

Código `0a7fd79baa2019dc55514e5ce693940d43569739` publicado com a nova opção
desativada nos dois serviços. Worker ativo às 08:25:06 de Brasília; receptor
ativo às 08:25:19. A execução anterior continuou `BOOKED`.

Os sete testes de intake no PostgreSQL descartável passaram, sem skips, em
117,273 segundos. Foram usadas conexões distintas e verificadas de owner e
runtime; nenhum fixture apontou para o banco operacional.

A primeira bateria de renovação teve três testes aprovados e uma falha no
fixture de conexão restrita. O fixture tentava executar `SET ROLE` a partir
do owner, que corretamente não tem essa associação no ambiente. A verificação
separada confirmou `InsufficientPrivilege`, SQLSTATE `42501`, enquanto a conexão
runtime real podia selecionar seu próprio papel. Nenhuma permissão foi ampliada.
O teste foi corrigido para usar a conexão runtime independente já fornecida.
A bateria de renovação deve ser repetida com esse ajuste antes da aplicação.

## Critério de conclusão operacional

A rodada só estará concluída após os testes de banco, implantação verificada,
preparação do intake e renovação legítima da agenda, seguidos das respostas reais
de Lucas no WhatsApp. É necessário comprovar a imagem nas mensagens, os três
eventos novos de agendamento, o evento correto no Calendar, o fechamento das
janelas de escrita e a entrega da confirmação final.

Voz, cancelamento/remarcação depois da reserva e briefing automático T−10 não
integram esta entrega de texto e não podem ser anunciados como liberados.
