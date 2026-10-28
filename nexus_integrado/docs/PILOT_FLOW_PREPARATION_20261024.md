# NEXUS — preparação do teste de fluxo

Checkpoint de 24/10/2026. Branch de trabalho: `morpheus/pilot-flow-20261024`.
Base examinada: `7b14d266105c07a5d16e96629c30890a55552ada`.
Composição com a entrega concorrente `7416cd31e19652ba46f31d21c62b68dac1563aa3`, preservada no [PR #86](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/86). Reserva anterior: #46, comentário 6379712344.

**Pronto para ensaio local com dados fictícios. Ainda não aprovado para um piloto integrado com pessoas pelo WhatsApp.** O objetivo continua sendo resolver a jornada do paciente pelo WhatsApp e recuperar vagas. Esta preparação não retira esse objetivo nem afirma que a integração externa já funciona.

## Atualização mais recente — validade de oferta de 300 segundos (28/10/2026)

Incremento sobre `f767aef8c45fd842a647a418d93d4a6f91df64f0`, no PR #86.
A decisão de produto de 25/10 na #47 exige 5 minutos de validade. O laboratório
ainda declarava e aplicava 20 minutos. Sete de dez regressões iniciais
reproduziram o desvio: aceitavam confirmação aos 300/301 segundos, inclusive
após reinício ou seleção anterior, sem respeitar a nova regra de produto.

A fixture e seu contrato agora exigem 5 minutos; `PilotLab` passa o parâmetro
explicitamente à criação das consultas iniciais e à cascata. O argumento
opcional atravessa `CascadeEngine` e `next_offer_for_vacancy` até `create_offer`.
O prazo absoluto continua no registro da oferta SQLite, sem renovação ao
reiniciar. A confirmação tardia falha antes da gravação mock, preservando
consulta original, eventos, revisões e operações do provedor simulado.
O relatório mede os prazos armazenados e inclui os vencimentos na linha do tempo.

**186 testes selecionados em 7 módulos PASS, zero falhas/erros/skips**, incluindo
13 novos casos (12 de validade e 1 da fixture). Cenário `passed_offline`, uma
vaga recuperada, duas antecipações, três eventos ativos no mock, TTL observado
300 s e zero inconsistências. Reprodução, relatório, log, hashes e falha inicial:
[offer-expiry-20261028](evidence/offer-expiry-20261028/README.md).

Escopo: laboratório novo e descartável. Consumidores genéricos que omitem o
argumento continuam com o padrão legado de 20 minutos; ofertas antigas não
são migradas, encurtadas nem reabertas. O prazo de resposta da lista de espera
e o desafio do `PilotPatientRequestGate` são controles separados e não foram
alterados. O relógio e o instante de início acima são somente os do ensaio
local; não constituem decisão sobre o runtime de integração da Skynet.
Nenhuma comunicação WhatsApp/Google/PG real foi executada. P1–P8/#47 continuam
sem promoção E2E por esta entrega; não é um requisito novo para executar M0.

## Histórico — autorização vinculada à consulta e integração local validada

Incremento sobre `f7c82ab1672ff6e63320ba172764e8b22a56e08d`, em 24/10/2026.
Implementado `PilotPatientRequestGate`, consumidor offline desativado por padrão,
com autorização de uso único vinculada à clínica/contato/canal/consulta/operação
e seleção exatas. Recibo é lido por resolvedor confiável do host; não aceitar
identidade ou `initiator=patient` como autorização de payload público. Emissão
exige revisão independente anterior, ainda simulada nos testes. Os bridges
existentes consomem a autorização na mesma transação que registra o pedido.

**173 testes selecionados em 8 módulos PASS, zero falhas/erros/skips; cenário
principal `passed_offline`.** Inclui 26 novos casos e a execução dos 8 testes
single-slot, 8 do outbox e 9 da fixture que haviam ficado pendentes em checkpoints
anteriores. Os resultados antigos abaixo são históricos. O teste com os quatro
papéis rejeita Bruno cancelar Ana, aceita o recibo fictício correto e conclui a
cadeia com uma vaga recuperada. Nenhuma identidade WhatsApp real foi provada.

Contrato, mapeamento dos campos do roteiro, reprodução e limites:
[PILOT_PATIENT_REQUEST_GATE_20261024.md](PILOT_PATIENT_REQUEST_GATE_20261024.md).
Evidência atual: [verification.json](evidence/patient-request-gate-20261024/verification.json).
Próximo: compor o resolvedor com custódia autenticada e prova da autoridade da
consulta na frente de integração existente; não duplicar ingress/owner/ChangeStore.
As entradas internas antigas continuam confiáveis; este gate não é autenticação
geral de endpoint. P1–P8 e #47 continuam sem prova E2E. Sem merge/deploy/envios.

## Incremento: single-slot persistente para a clínica sintética

Origem fixa deste trabalho: `5357a9c49689faf8adcca7f3760ef18c5203db76` (PR #86). **Commits de código publicados:** `0f58170f500fe04d982f3dba426665378e88b1a3` (policy/primeira bateria) e `d614d0493691edc5a74d808eb1cc0fddd4a70a3d` (guard de aceite/bridge), com base original `5357a9c...`. O checkpoint documental desta rodada acompanha a mesma branch, com HEAD verificável no PR. Arquivos Git blobs da entrega: `cascade.py=0ad1028decb109e809c9d214ebc819adce1c065c`, `pilot_slot_policy.py=0aea0b3f1c14592bae4469aa09b5b17301c14d42`, `pilot_flow_scenario.py=132e1f1fdaee6091a7047d8f21b818a613ba4b0e`, `advance_bridge.py=67a6a9cb56a66ca978b0412e85f6740d364ca059`, `test_pilot_slot_policy_sqlite.py=171f7df4bf3237abb043635fadecc60c045127dc`, `test_pilot_single_slot_cascade.py=eb480307bb9b8ed15d123ee66482c8d8e0f6ec08`. Leitura direta do código identificou que `single_slot` era apenas atributo mutável do worker: `_dispatch` e `_reconcile` o consultavam sem estado durável, enquanto prioridade da espera e teto de cadeia já consultavam SQLite. Em cenário com worker anterior e modo multivaga, a configuração estrita de outro worker não era propagada. Trata-se de **lacuna de configuração comprovada na fonte**, não falha observada em WhatsApp ou Google.

Foi acrescentado `cascade_slot_policy` por clínica (opt-in monotônico, `single_slot=1`), registrado na transação SQLite da agenda; `CascadeEngine` agora oferece `persist_single_slot=True` quando `single_slot=True`. Reabrir um worker com `single_slot=False` depois do opt-in é rejeitado. Workers anteriores consultam a política no dispatch e na reconciliação dos menus pendentes: uma opção multivaga pré-existente passa a ser inválida para a cascata estrita, sem mudar a consulta original. `PilotLab` opta explicitamente por essa política, preservando o comportamento multivaga de clínicas fictícias legadas que nunca optaram pelo piloto estrito. Não há operação de relaxamento da política. A flag em memória não substitui a consulta persistida.

**Validação nesta rodada:** 9/9 testes isolados do **novo armazenamento SQLite** aprovados com `python -m unittest discover -s tests -p test_pilot_slot_policy_sqlite.py -v` e compilação dos dois arquivos Python. SHA-256 local do módulo `7f3c7176000c284175328fe8179fb17f8c447e7bebf462defc74a4f4e1948fab`; do teste `f9054c9ba605b33fb7e1d38f5683decb0ca9cf8640390839dc489bd709353a06`; do teste de integração escrito `f74e30c95888d0a1f5c697bd89bd512674982df050d10442693d9c753371515a`. Os **8 testes de integração contra CascadeEngine real foram escritos, mas NÃO executados**: o terminal não alcança `github.com` (DNS), impossibilitando clonar o checkout completo; as fontes alteradas vieram do conector GitHub com blobs SHA conferíveis. Não somar estes resultados à suíte histórica de 245, não atribuir sucesso integrado.

**Correção adicional de fronteira:** a revisão pós-commit verificou que uma resposta ao convite antigo poderia chegar **antes** de `tick`: o ramo `CascadeEngine.respond` chamava `agenda.respond` antes de reconciliar a política. O bridge protegido também podia iniciar/finalizar uma operação antiga após o opt-in. O módulo `pilot_slot_policy` agora expõe `automatic_menu_allowed`, usado pelo `AdvanceBridge.stage`, `AdvanceBridge.process` antes do mock externo e de novo antes do commit local; resultado incerto vira `review_required`, não confirmação. `CascadeEngine.respond` rejeita e marca obsoleto o menu automático de múltiplos horários. Pedidos próprios continuam separados: o predicado não autentica a origem `patient`. Foram acrescentadas três regressões do predicado (dentro dos 9/9 locais) e um teste de integração escrito (dentro dos oito pendentes). Necessária revisão independente especialmente deste guard e execução real do conjunto integrado.

**Limites:** SQLite local, nenhuma trava distribuída para Google/Meta, nenhuma migração de produção, nenhuma notificação real. Integração do pedido autenticado do paciente, limites persistidos de contato/dia, correspondência da agenda oficial, avisos ao responsável e gates P1–P8 continuam pendentes. Não misturar workers anteriores à política persistida em ambiente operacional. Próximo passo: executar os 8 casos de integração no checkout completo, corrigir eventuais falhas e validar com cenário `python3 pilot_flow_scenario.py` antes de revisão independente. Distribuição humana continua **pendente**: quatro papéis sintéticos de pacientes não confirmam quatro pessoas totais nem convocação.

## Incremento: adiamento solicitado pelo paciente

O adiamento protegido foi implementado sobre `6ebe42a` e composto com a persistência do teto da cadeia em `a2ec74f`. A consulta pode ir para um horário posterior por pedido explícito, no mesmo profissional/unidade/serviço, usando o coordenador existente. Validação final: 245 testes selecionados em 8 módulos, incluindo 12 novos casos do adiamento e os 9 testes do teto persistido. Detalhes e evidências em [PILOT_PATIENT_POSTPONEMENT_20261024.md](PILOT_PATIENT_POSTPONEMENT_20261024.md). A origem do pedido ainda depende da aplicação confiável; a autenticação pelo WhatsApp continua pendente.

## Resultado demonstrado

O cenário executável confirma, em três bancos SQLite separados, o cancelamento de Ana, a antecipação consentida de Bruno, a antecipação consentida de Carla e o novo agendamento de Diego. Reinicia os componentes entre etapas, repete solicitações já concluídas e verifica a agenda local e o provedor simulado.

| Medida | Resultado do ensaio |
|---|---:|
| Vagas ocupadas antes do cancelamento | 3 |
| Vagas ocupadas após cancelar, sem recuperação | 2 |
| Vagas ocupadas ao terminar | 3 |
| Antecipações de consultas existentes | 2 |
| Novo agendamento da lista de espera | 1 |
| Vaga recuperada contra o cenário de apenas cancelar | 1 |
| Mensagens realmente enviadas | 0 |
| Gravações no Google ou no sistema real da clínica | 0 |
| Comparecimento e receita realizados | Não medidos |

A verificação da composição `6ebe42a` cobriu **482 testes em 22 módulos**, incluindo **18 novos testes dos limites e 8 testes da prioridade persistida**. É evidência histórica dessa composição, não reexecução do HEAD após alterações. O registro detalhado e os hashes estão em [verification.json](evidence/pilot-flow-20261024/verification.json), [verification.log](evidence/pilot-flow-20261024/verification.log) e [scenario.json](evidence/pilot-flow-20261024/scenario.json). A validação focada da atualização de persistência abaixo é separada; não somar contagens sobrepostas.

## Atualização — teto de cadeia persistente

Incremento sobre `6ebe42a385da4d4162d5553eeef92f099c32236f`, na mesma branch/PR.
Antes, um worker configurado com limite 1 voltava ao padrão 2 após reinício;
outro worker já aberto também continuava usando 2. Seis regressões reproduziram
esse desvio, incluindo uma segunda mudança já preparada no bridge protegido.

`cascade_depth_policy` agora registra o teto por clínica no SQLite. Omitir
`max_depth` herda o valor salvo; para clínica nova, o padrão continua 2.
Um valor explícito menor reduz o teto atomicamente. Um valor maior é rejeitado:
não há API de relaxamento ou redefinição neste incremento. Os workers consultam
o limite vigente, inclusive antes/depois da gravação simulada já protegida pelo
bridge. A leitura fora da transação própria usa conexão somente leitura para
não tentar adquirir um segundo lock de escrita na mesma agenda.

O coordenador anexado à transação usa a mesma política; um parâmetro explícito
divergente é rejeitado. Uma atualização revertida por rollback não muda o teto.
Ofertas preparadas sob limite anterior são revalidadas no aceite. O teto não
revoga retrospectivamente mudanças já concluídas. Não equivale a lock distribuído
do Google nem a garantia de atomicidade de configuração e provedor externo.

Validação final deste incremento: **162 testes selecionados em 8 módulos PASS**,
zero falhas/erros/skips, incluindo 9 novos testes. Não houve reexecução global
nem dos 482 casos históricos. Comando local em `nexus_integrado`:

```python
import unittest
names = ('test_pilot_persistent_depth.py', 'test_cascade.py',
         'test_cascade_outbox.py', 'test_cascade_stress.py',
         'test_pilot_cascade_limits.py', 'test_pilot_flow_policy.py',
         'test_advance_bridge.py', 'test_cancel_bridge.py')
suite = unittest.TestSuite(unittest.TestLoader().discover('tests', pattern=n) for n in names)
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
```

As fontes da base foram conferidas por hash; somente `cascade.py`, o novo teste
e este checkpoint mudaram. A implementação concorrente de origem/limite por
consulta foi preservada; a alternativa local não publicada foi abandonada.
Testes usam SQLite e provedor simulado, sem PostgreSQL/Meta/Google reais.
Antes de reutilizar um laboratório com teto reduzido, não reabri-lo passando
explicitamente um teto maior: omitir a opção ou preparar outro laboratório
descartável. Não misturar versões de workers: código antigo não consulta esta
tabela. limites de contato e configuração do serviço integrado
continuam pendentes de política persistida.

## Executar sem serviços externos

Requisitos: Python 3.12 com banco de fusos IANA, biblioteca padrão e checkout desta branch. Não exige credenciais de paciente, Google, Meta, Render ou PostgreSQL.

```bash
cd nexus_integrado
python3 pilot_flow_scenario.py
python3 verify_pilot_flow.py --report-dir /tmp/nexus-pilot-verification-20261024
```

Usar uma pasta nova de relatório por rodada. O cenário cria e remove seus próprios bancos temporários; não apontar testes para bancos operacionais. A suíte inclui HTTP somente em loopback. Os testes do provedor são simulações locais, sem chamadas Google/Meta. A fixture é [pilot_flow_20261024.json](../fixtures/pilot_flow_20261024.json); as datas de maio de 2031 são um relógio fixo de laboratório, não uma data marcada com participantes.

## Política proposta para este piloto

1. O NEXUS pode propor no máximo **uma antecipação automática por consulta**. O limite usa o identificador da consulta e seu histórico persistido, não apenas o número de telefone ou a memória do processo. Um novo atendimento futuro é outra consulta.
2. Cada cadeia admite **duas antecipações automáticas no máximo**. Ao atingir esse limite, uma pessoa elegível sem consulta pode ocupar a vaga restante. Não se desloca uma terceira consulta para continuar a cadeia.
3. Uma pessoa elegível na lista de espera tem preferência para preencher diretamente a vaga. Isso reduz o número de pacientes deslocados. A fixture faz Diego aceitar apenas H3 para exercitar também as duas antecipações.
4. Uma oferta automática contém uma vaga específica; não abre várias ramificações de uma cascata. O paciente vê data, hora, profissional e unidade antes de aceitar.
5. Autorização para receber ofertas e aceite daquela mudança são registros diferentes. Silêncio não é aceite; recusa ou expiração mantém a consulta original quando nenhuma gravação externa ocorreu.
6. A validade da oferta é **5 minutos/300 segundos**, conforme a decisão de produto na #47 em 25/10. No laboratório, começa em `Offer.created_at`, fornecido pelo relógio fictício, e termina em `expires_at` persistido; `now >= expires_at` rejeita o primeiro aceite. Seleção prévia não prorroga a validade. Isso não define nem altera o prazo de resposta da lista de espera e não garante reserva externa. O instante inicial do runtime real permanece com a frente de integração.
7. Um pedido explícito do paciente para remarcar continua válido mesmo após uma antecipação. O servidor precisa verificar identidade e intenção; um campo enviado pelo cliente não pode liberar exceções.
8. As regras de serviço, profissional, duração, equipamento, intervalo e necessidade de avaliação humana continuam valendo. A otimização não altera prioridade clínica nem escolhe pacientes por maior preço.
9. A confirmação final só é enviada depois de comprovar o resultado na agenda oficial. Estado pendente, divergente ou incerto interrompe a cadeia afetada e entra em revisão; nunca se inventa sucesso ou se solta uma vaga ainda incerta.
10. A clínica autoriza previamente as rotinas que o sistema pode executar. Aprovação humana por caso fica para exceções e falhas; o paciente não precisa sair do WhatsApp para pedir essa revisão.

Os itens acima são decisões propostas para um piloto controlado, não uma declaração de conformidade jurídica ou garantia de ocupação permanente. O teto por cadeia limita deslocamentos; ainda não é um limite global de contatos por pessoa/dia. Esse controle adicional está na lista de pendências.

## Cenário principal e papéis

Todas as datas e pessoas abaixo são fictícias. Um único dentista, uma unidade e um serviço de 30 minutos.

| Papel | Estado inicial | Preferência fictícia | Ação durante o teste | Estado final esperado |
|---|---|---|---|---|
| Ana | H1: 02/05/2031, 10h | Apenas H1 | Solicita cancelamento e confirma a intenção | Sem consulta ativa |
| Bruno | H2: 03/05/2031, 10h | H1 ou H2 | Aceita a oferta para H1 | H1 |
| Carla | H3: 04/05/2031, 10h | H2 ou H3 | Aceita a oferta para H2 | H2 |
| Diego | Lista de espera, sem consulta | Apenas H3 | Aceita um novo agendamento em H3 | H3 |
| Dentista/responsável | Visão da agenda de teste | Acesso separado do paciente | Confere cada alteração e recebe aviso correspondente | Agenda coincide com o registro oficial |
| Observador | Sem poder de alterar consultas | Evidência pseudonimizada | Anota tempos, mensagens e divergências | Relatório completo |

Há uma diferença a resolver na escala humana: a issue #78 menciona quatro pessoas incluindo responsável/observador; #79 e o roteiro anterior trabalham com quatro papéis de pacientes além do responsável. **Quatro papéis de pacientes não significam cinco ou seis voluntários já confirmados.** Se houver somente quatro pessoas, pode-se fazer uma rodada de simulação com papéis alternados e reset entre sessões. Para comprovar identidades e concorrência no WhatsApp, serão necessárias identidades de teste separadas; não reutilizar uma conversa como prova de dois pacientes simultâneos. A alocação real, os números e a data permanecem pendentes.

## Roteiro para o facilitador e os participantes

Antes da rodada, anunciar que é um teste com dados fictícios. Cada pessoa recebe somente seu papel, seu horário inicial e as ações abaixo. Ninguém compartilha códigos, credenciais ou dados reais de saúde. O observador não deve orientar o botão correto durante uma etapa de avaliação de compreensão.

1. **Preparação:** o facilitador confere H1/H2/H3 ocupadas por Ana/Bruno/Carla; Diego não tem consulta. Confere também a lista de espera e as preferências. Registra o identificador da rodada e o estado inicial.
2. **Ana:** escreve “Quero cancelar minha consulta de [data/hora]”. Confirma quando o sistema apresentar exatamente qual consulta será cancelada. A vaga não entra na cascata enquanto o cancelamento oficial não estiver comprovado.
3. **Bruno:** aguarda uma oferta para H1. Confere os dados e aceita. Antes da confirmação final, H2 não pode ser oferecida a Carla. Depois da confirmação, verifica que sua consulta ficou em H1 e que não recebe nova antecipação para a mesma consulta.
4. **Carla:** repete a conferência e o aceite para H2. Somente após a gravação confirmada H3 pode ser ofertada.
5. **Diego:** aceita H3 como novo agendamento. Não deve receber uma mensagem dizendo que sua consulta foi “remarcada”, pois ele não tinha consulta ativa.
6. **Dentista/responsável:** confere cancelamento e alterações na agenda oficial, por identidade própria. No piloto integrado, verifica também o recebimento dos avisos com data e hora completas, sem expor dados de outros pacientes na conversa de cada um.
7. **Observador:** verifica o estado final, ausência de sobreposição, número de confirmações e vínculo entre aceite, gravação e mensagem. Anota qualquer intervenção humana. Repete cliques somente na rodada destinada a duplicidade.
8. **Encerramento:** ninguém segue clicando em menus antigos. O facilitador interrompe o fluxo, reconcilia pendências e remove somente registros de teste identificados pela rodada, preservando evidência mínima. Não usar limpeza global de agenda.

Nas rodadas negativas, resetar o laboratório antes de trocar o desfecho: Bruno recusa; Bruno não responde até expirar; a vaga é ocupada por outro usuário antes do aceite; um aceite é repetido; o processo reinicia; tenta-se uma terceira antecipação; o paciente pede uma remarcação por iniciativa própria. O comportamento esperado está na [matriz de teste](PILOT_FLOW_TEST_MATRIX_20261024.md).

## Mensagens de referência para o teste

Estas são propostas de texto, não mensagens enviadas nem templates aprovados pela Meta. Usar datas completas e o fuso local no piloto real.

| Momento | Texto esperado |
|---|---|
| Convite opcional | “Surgiu uma opção para antecipar sua consulta de [original] para [novo], com [profissional], em [unidade]. Você deseja solicitar essa mudança? Aceitar / Manter horário.” |
| Aceite recebido | “Recebi sua escolha. Estou verificando e registrando a alteração. Aguarde a confirmação.” |
| Sucesso comprovado | “Sua consulta foi remarcada para [data/hora], com [profissional], em [unidade].” |
| Recusa sem alteração | “Tudo bem. Seu horário de [original] foi mantido.” |
| Oferta expirada sem alteração | “Essa oferta expirou. Não fizemos essa mudança; seu horário de [original] foi mantido.” |
| Novo agendamento de Diego | “Seu agendamento está confirmado para [data/hora], com [profissional], em [unidade].” |
| Resultado externo incerto | “Ainda não consegui confirmar o resultado da alteração. A equipe está verificando e retornará por aqui. Aguarde antes de considerar um novo horário confirmado.” |
| Pedido do paciente após antecipação | “Posso verificar outra opção. Qual período funciona para você?” |
| Pedido de atendimento humano | “Vou encaminhar sua solicitação à equipe por aqui.” |

Se houver evidência de que uma escrita externa pode ter ocorrido, não usar a frase “seu horário foi mantido” sem reconciliação. Não divulgar para um paciente quem cancelou ou ocupava a vaga. No ambiente local, a saída técnica deve continuar exibindo que a confirmação é simulada.

## Integração que mantém a proposta pelo WhatsApp

O WhatsApp é a interface do paciente; a agenda oficial é a autoridade sobre o compromisso. O fluxo desejado é: identificar paciente e clínica, interpretar a solicitação, verificar regras, apresentar a opção, colher aceite, registrar intenção durável, gravar/revalidar na origem, confirmar ao paciente e atualizar o responsável. Uma falha de envio após a gravação não cancela a consulta: repetir somente a notificação, com a mesma correlação.

| Situação da clínica | Caminho de implementação | Evidência exigida |
|---|---|---|
| Google é realmente a agenda oficial | Adaptador de escrita autorizado, vínculo exato de evento e reconciliação | Criar, mover e cancelar; reler por sessão independente; tratar edição concorrente |
| Sistema da clínica é oficial e tem API | Adaptador direto para essa API; Google pode ser uma visualização | Alteração identificada e verificada dentro do sistema principal |
| Google recebe uma cópia do sistema | Validar suporte de escrita no caminho inverso com documentação e teste | Uma edição externa altera o mesmo compromisso na origem, sem duplicar ou desfazer |
| Sem API ou sincronização de retorno comprovada | Operação assistida: equipe registra na origem e informa conclusão ao NEXUS | Registro oficial verificado antes de responder; medir trabalho manual e tempo |

A última opção mantém a conversa do paciente no WhatsApp, mas não comprova autonomia administrativa nem escalabilidade. Não apresentar edição manual oculta como automação completa. Qualquer automação de interface futura precisa de avaliação específica; não foi implementada aqui. Identificar o sistema real da clínica e seu ambiente de testes continua sendo indispensável para escolher o adaptador.

Documentação primária consultada em 24/10/2026: o Google admite alteração de um evento com autorização adequada ([events.update](https://developers.google.com/workspace/calendar/api/v3/reference/events/update)). A verificação condicional com `If-Match` protege a versão daquele recurso; uma divergência retorna 412, e inserções não têm essa mesma modificação condicional ([versões de recursos](https://developers.google.com/workspace/calendar/api/guides/version-resources)). **Consequência de arquitetura:** isso não estabelece, por si só, uma trava de disponibilidade global nem sincronização com o software de outra empresa. O mock SQLite faz uma verificação atômica que não deve ser presumida no Google real.

A [política oficial do WhatsApp](https://business.whatsapp.com/policy), atualizada em 23/09/2026, exige autorização para contato e respeito à saída, prevê templates aprovados para iniciar conversas e restringe respostas livres à janela de atendimento de 24 horas. O piloto integrado deve registrar qual modalidade foi usada e testar o caminho de atendimento humano. Uma execução dentro da janela não valida as ofertas proativas fora dela. A página técnica de envio retornou 429 nesta consulta; a decisão acima está sustentada pela política oficial acessível, não por suposição sobre um template já aprovado.

## Portões de liberação do piloto integrado

Todos abaixo estão **pendentes de evidência externa nesta branch**, salvo quando houver referência explícita a outra execução com mesmo commit/configuração. Deploy saudável e teste unitário aprovado não substituem esses registros.

| Portão | O que falta demonstrar | Responsável funcional |
|---|---|---|
| P1 — identidade e participantes | Clínica, profissional, serviço, agenda, números de teste, consentimento, papéis, data/fuso e responsável pela interrupção | Coordenação do piloto |
| P2 — agenda oficial | Nome do software, caminho autorizado de escrita, event/booking ID e leitura independente do resultado | Integração de agenda |
| P3 — ida e volta do WhatsApp | Mensagem de entrada autenticada, resposta no destinatário correto e correlação de entrega | Integração de mensagens |
| P4 — transação e recuperação | PostgreSQL/ambiente efetivo; concorrência entre processos; replay; evento duplicado; falha entre origem e estado local | Backend/QA |
| P5 — fluxo completo | Criar, remarcar, cancelar, recuperar vaga e avisar responsável no mesmo ensaio rastreável | QA/coordenação |
| P6 — controle da cascata | Mesmo teto após restart; oferta expirada/recusada; opt-out; contador por consulta e por cadeia no serviço implantado | Backend/QA |
| P7 — visibilidade e privacidade | Visão autorizada do dentista, isolamento entre clínicas e ausência de dados de outro paciente | QA/responsável |
| P8 — interrupção e saída | Pausa efetiva dos workers, nenhuma liberação incerta, reconciliação e limpeza seletiva de registros de teste | Operação |

Critérios de reprovação imediata: confirmação falsa, paciente/destinatário incorreto, sobreposição não autorizada, segunda antecipação automática da mesma consulta, terceira antecipação da cadeia, alteração sem aceite, exposição de dados de outro paciente ou recuperação que duplica efeitos. Meta de resposta e tolerância de atraso devem ser definidas antes do teste; ainda não há medição externa para fixá-las como resultado.

## Alterações desta branch e limites conhecidos

- `workflow.py`: consulta o histórico persistido para limitar antecipações; distingue origem automática de pedido explícito; mantém o limite automático depois de pedido do paciente; permite menu restrito a uma vaga.
- `cascade.py`: padrão reduzido de 32 para 2 deslocamentos, permite novo agendamento no fim da cadeia, guarda profundidade e rejeita oferta fora do orçamento. O laboratório ativa `waiting_list_first=True`, preservando a implementação concorrente: essa prioridade é persistida por clínica em `cascade_candidate_policy`. Workers reiniciados e já construídos consultam a política no dispatch; ofertas pendentes não são revogadas por uma troca de prioridade. Clínicas sem ativação conservam a ordem legada. Não há operação de desativação nesse patch. Não presumir que todo ambiente já foi configurado para o piloto.
- `advance_bridge.py`: não zera mais a profundidade após uma mudança protegida; revalida política antes da escrita e no commit local; estado incerto permanece em revisão.
- Fixture, cenário executável, 18 testes adicionais, verificador e evidências reproduzíveis.
- A origem `patient` é uma entrada interna confiável, **ainda sem jornada WhatsApp autenticada conectada**. O `AdvanceBridge` protegido agora aceita antecipação ou adiamento solicitado pelo paciente no mesmo profissional/unidade/serviço. Ofertas automáticas continuam limitadas a antecipar. O caminho com provedor real permanece pendente.
- Histórico legado de antecipação já conta para o limite. Ofertas antigas sem `initiator` são lidas como `nexus`. Código antigo não entende necessariamente snapshots escritos com o campo novo: não operar versões antigas e novas no mesmo SQLite. Antes de eventual adoção, planejar backup, migração e reversão com estado compatível. Não houve migração ou deploy nesta preparação.
- Os parâmetros genéricos permitem cenários sintéticos maiores apenas em laboratórios configurados inicialmente com esse teto. O piloto usa duas mudanças e uma vaga. Prioridade da espera e teto da cadeia estão persistidos; o teto pode ser reduzido, nunca aumentado por reinício. Faltam os demais parâmetros de política persistidos e validados pelo serviço integrado, além de limites de contatos por paciente e duração da campanha.
- Não foram medidos comparecimento, satisfação, recuperação financeira, latência externa ou taxa de sucesso real. “Agenda sempre cheia” permanece um objetivo, não uma garantia comercial.

## Medição do piloto

Registrar por rodada: identificador, commit, configuração, clínica fictícia, papel, etapa, horário UTC e local, ID de mensagem pseudonimizado, ID de operação, consulta original/destino, aceite, estado oficial antes/depois, recibo de gravação, entrega da confirmação, duração, reinícios, intervenção humana e resultado. Não registrar tokens, conteúdo clínico ou telefones em evidência versionada.

Separar: (a) vagas recuperadas; (b) consultas apenas deslocadas; (c) novos agendamentos; (d) atendimentos realizados; (e) receita recebida. Uma cadeia de duas antecipações e uma entrada pode recuperar uma vaga, não três. Para avaliar faturamento depois, acompanhar comparecimento e receita líquida, custos e uma base de comparação definida; não atribuir toda a receita da agenda ao NEXUS.

## Continuidade das próximas oito execuções

O usuário autorizou substituir uma tarefa Trinity se a cota estivesse cheia. A criação de uma nova tarefa encontrou o limite de 15 ativas; foi reaproveitada **“Trinity — Projeto NEXUS”**, ID `6adae0c88ef88191bb7e31700190b5e9`, agora **“NEXUS — programação por 8 horas”**. A última configuração consultada, atualizada pela rodada concorrente às 04:17 UTC, confirma oito execuções em 24/10/2026, de **02:15 a 09:15, America/Sao_Paulo**, a cada hora (`FREQ=HOURLY;COUNT=8`). Ela substitui o intervalo inicialmente preparado de 01:56–08:56. Isso agenda rodadas de trabalho, não promete processamento contínuo entre elas. Nenhuma outra tarefa foi removida nesta operação.

Cada rodada deve consultar este checkpoint e as issues [#46](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46), [#47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47), [#78](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/78) e [#79](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/79). Usar a mesma branch, verificar seu SHA antes de escrever e preservar trabalho alheio. Não refazer testes já aprovados sem mudança relevante, falha nova ou preocupação não resolvida.

Ordem sugerida, adaptada às evidências disponíveis:

1. Revisar a correção e os 18 novos testes; procurar caminhos que contornem contadores ou aceites e produzir achado concreto.
2. Fechar contrato do adaptador da agenda oficial, sem inferir retorno ao software da clínica a partir de mera visualização no Google.
3. Preparar rastreio de mensagem/aceite/operação/confirmação e validação da origem `patient`; não publicar endpoint que aceite essa origem sem verificar intenção.
4. Adiamento protegido solicitado pelo paciente implementado e testado no laboratório; compor agora a entrada autenticada com os contratos existentes, preservando recuperação e confirmação somente após prova da gravação.
5. Completar a política por clínica e os pontos de configuração do serviço: prioridade da espera e teto de cadeia já persistidos localmente; `single_slot`, limites de contatos e composição com o serviço ainda pendentes.
6. Complementar teste de concorrência e retomada no backend efetivo, se houver ambiente isolado autorizado. Falta de PostgreSQL não autoriza uso do banco Render operacional.
7. Revisar as instruções dos participantes, a matriz e evidências de Google/WhatsApp disponibilizadas por outras frentes; registrar exatamente o que ainda bloqueia P1–P8.
8. Consolidar relatório final com alterações, testes, resultado, limitações e próximo ensaio executável. Não afirmar que as oito rodadas concluíram antes de observar seus resultados.

Sem merge, deploy, custo novo, uso de credenciais reais, envio a pessoas ou alteração de agenda operacional nesta tarefa. Se uma integração depender de informação ainda ausente, registrar o bloqueio e continuar a preparação independente; não produzir apenas atualizações repetidas de status.

Guia já preparado para leitura pelos participantes: [NEXUS_Guia_dos_Participantes_Teste_Piloto.docx](https://chatgpt.com/library?file_id=libfile_ca8a1282c6d881918b329511a4c06d5a&account_id=personal). A escala humana deve respeitar a distinção entre papéis e número de voluntários explicada acima.


## Atualização — conciliação de regressões single-slot (24/10/2026; Morpheus)

**Origem fixada:** PR #86 DRAFT, branch `morpheus/pilot-flow-20261024`;
anterior `6ccf0eb181dc890c071812f290de49db49a7dca8`.
Revisão independente no mesmo SHA:
[#46/6380408737](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6380408737)
e [review PR86](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/86#pullrequestreview-5637016185).
No HEAD analisado nessa revisão, **17 testes focados PASS** após três correções de assertions
na branch `review/morpheus-pr86-single-slot-20261024`; em sete módulos
**117 executados, 116 PASS, 1 FAIL**, sendo o único FAIL
`test_advance_bridge.AdvanceBridgeTests.test_52_legacy_unprotected_mode_stays_local_only`.
Essas contagens são **da revisão do SHA anterior**, não de uma execução desta composição.

**Causa reproduzida documentalmente pela revisão:** a fixture oferece vários slots
a um paciente já agendado; `SchedulingService` constrói `CascadeEngine` com
`single_slot=True` mesmo quando o bridge externo está desabilitado.
O guard de `CascadeEngine.respond` rejeita corretamente o menu automático
multivaga com `reason=single_slot_policy`. O teste antigo exigia
`local_confirmed`; a expectativa era incompatível com o comportamento
protegido. Esta rodada não mudou o guard nem afrouxou o limite.

**Código nesta atualização:**
- `581d6660f0eceebb0f7aaff851fac53c01c057d6`:
  `nexus_integrado/tests/test_advance_bridge.py`, agora verifica rejeição
  do menu multivaga sem mudar `s3`, sem escrita Google ou mensagem; acrescenta
  `test_53_unprotected_mode_single_option_stays_local_only`, com oferta
  sintética reduzida a uma escolha antes do clique, esperando confirmação
  **somente local**, nunca provedor.
- `c46ccd59ef51883f8083889a0cda6b47b0405902`:
  incorpora **exatamente** o blob `04751f97c99db8d4ff69f93c0cd530e5d5deaa9c`
  da revisão independente `a418555428eab5d0ab5157a6b7519b6c1a13744c`
  em `nexus_integrado/tests/test_pilot_single_slot_cascade.py`; as três
  consultas ao helper protegido voltam a ocorrer sob `agenda.lock`.
  Nenhum arquivo da implementação (bridge, cascade, OAuth, PG, Meta ou Google) mudou.
- O blob do teste de bridge atualizado é
  `2e766e84aceb080dd7da7703c62ba8494f9ca5c5`.
  Origens, dois caminhos e escopo foram registrados **antes** das edições em
  [#46/6380796647](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6380796647)
  e [#46/6380812619](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6380812619).

**Verificações realmente executadas nesta rodada:**
```bash
git ls-remote https://github.com/lucaspersonaljundiai-blip/nexus-agente.git HEAD
# FALHOU: DNS / Could not resolve host: github.com; sem clone integral

# Dois arquivos pequenos foram copiados literalmente do conector GitHub,
# preservando conteúdo e blobs do SHA 6ccf0eb:
git hash-object nexus_adaptacao/pilot_slot_policy.py tests/test_pilot_slot_policy_sqlite.py
# 0aea0b3f1c14592bae4469aa09b5b17301c14d42
# 171f7df4bf3237abb043635fadecc60c045127dc
PYTHONPATH=. python -m unittest discover -s tests -p test_pilot_slot_policy_sqlite.py -v
# 9 testes SQLite/helper PASS; 0 falhas/erros, 0 skips
```
Os **9 testes** exercitam a política persistida **que não mudou** nesta
rodada; não são execução dos novos `test_52`/`test_53`. O novo teste de
bridge e o teste com assertions da revisão foram conferidos no conteúdo e no
SHA GitHub, mas **NÃO executados localmente** nesta composição pela
indisponibilidade do checkout e das demais dependências. Sem CI confirmada,
teste com banco PostgreSQL real ou integração WhatsApp/Google.

**Checkpoint/continuidade:** após estes dois commits, HEAD de código
`c46ccd59ef51883f8083889a0cda6b47b0405902`; o commit que
salvar esta seção passa a ser o novo HEAD. Próxima ação é materializar
o checkout integral em versão fixa e executar somente os módulos afetados
(`test_advance_bridge.py` e `test_pilot_single_slot_cascade.py`), verificar
`test_52` e `test_53`, corrigir falhas efetivamente observadas, e conferir
novamente o cenário fictício se houver mudança semântica. A revisão independente
não foi substituída por autovalidação. P1–P8 permanecem pendentes de evidência
real; manter quatro **papéis** fictícios de pacientes e alocação humana
conforme decisão formal da coordenação; nenhuma convocação nesta rodada.
Nenhum merge, deploy, credencial, agenda real, mensagem ou custo.


## Incremento Morpheus — limite de tentativas de convite automático por paciente/dia (24/10/2026)

**Base fixada:** PR #86 DRAFT, branch `morpheus/pilot-flow-20261024`, parent `865df970ef421c7883fbdf9c17207e349aee82dc` (tree `b0790368d0f04529a284341c416dfd6a72efb608`). Reserva anterior ao código: issue #46, comentário #6381333639. Revisão independente de `865df97` já fechou 61/61 testes de bridge/single-slot; esses casos **não foram repetidos** nesta rodada.

**Lacuna no código:** `CascadeOutbox.claim` podia conceder vários leases de ofertas automáticas diferentes para o mesmo paciente em um dia. Retry de um mesmo lease tampouco possuía um registro de consumo de quota por paciente/convite. A nova proteção é um teto de **tentativas locais autorizadas**, não contagem de mensagens realmente enviadas ou entregues, porque o piloto não tem transporte real.

**Código preparado nesta composição:** módulo novo `nexus_adaptacao/pilot_contact_policy.py` cria `cascade_contact_policy` (limite 1..20, opt-in e redução monotônica, fuso fixado por clínica) e `cascade_contact_attempts` (chave idempotente `clinic_id/offer_id`). O dia é calculado em `America/Sao_Paulo` por padrão; o identificador de paciente é fictício/pseudônimo. `CascadeEngine` agora aceita `max_daily_contact_attempts=None|1..20`, herdando o valor persistido no reinício. O `PilotLab` sintético habilita **1 tentativa por paciente/dia**. `CascadeOutbox.claim` reserva capacidade atomicamente antes do lease; se esgotada, deixa a oferta sem lease e passa a outros candidatos. `preflight` e `acknowledge` também verificam a reserva (inclusive opt-in posterior a lease legado). O mesmo `offer_id` só ocupa uma unidade de quota, inclusive após retry/reinício. Pedidos de iniciativa `patient` não são contabilizados como convites automáticos.

**Fontes Git blobs do incremento:** `pilot_contact_policy.py=cc6ab46a489430d2f821f663905ca14a2e808f59`, `test_pilot_contact_policy_sqlite.py=a5e6f2614aece679d7ef6ca459d2e4c3971bc05f`, `test_pilot_contact_policy_outbox.py=a0e9d17e93a1a22333f53b523ba53751b2191b9d`. Mudanças dos arquivos existentes sobre os blobs-base: `cascade.py 0ad1028decb109e809c9d214ebc819adce1c065c → 4f0e8fdaacd93d0b0f323ecaeaf731c706ce918b`; `cascade_outbox.py 74d9ff38f1cc3e6d49afc47853c3cf056e418248 → 49e3e9853dd636f830bb6c9d4726899ec5f3f985`; `pilot_flow_scenario.py 132e1f1fdaee6091a7047d8f21b818a613ba4b0e → 9c354a20f77cd0cd65477149d05be2739b66dac7`.

**Validação realmente executada, local sem rede:** Python 3.13.5; `cd /mnt/data/nexus_pilot_patch && PYTHONDONTWRITEBYTECODE=1 python -m unittest -v test_pilot_contact_policy_sqlite.py`: **10/10 PASS, zero falhas e erros**. `python -m py_compile pilot_contact_policy.py test_pilot_contact_policy_sqlite.py test_pilot_contact_policy_outbox.py`: PASS. Os três blobs novos publicados correspondem aos `git hash-object` dos bytes usados localmente. **NÃO executados:** os 3 testes do módulo de integração `test_pilot_contact_policy_outbox.py` (redigidos e compilados), os testes da cascata real sobre esse novo HEAD, o cenário completo e CI; o checkout total não está disponível neste container (DNS `github.com` não resolve). Não converter testes auxiliares em aprovação dos guards alterados.

**Sem equivalência com sistema externo:** a quota SQLite é transacional dentro da agenda LOCAL; não controla contatos iniciados em outra origem, outras versões de worker ou o provedor Meta. A primeira tentativa de um offer pode consumir quota mesmo que o envio não ocorra (escolha conservadora). Retry do mesmo convite não é garantia de deduplicação no provedor. Nenhuma confirmação Google, PostgreSQL real ou WhatsApp foi feita. O ciclo principal mantém **quatro papéis fictícios**; distribuição de pessoas e P1–P8 continuam pendentes. Sem merge, deploy, migrações de produção, contato real ou custo.

**Próximo passo:** materializar checkout real da composição e executar só `test_pilot_contact_policy_outbox.py` e, se passar, `pilot_flow_scenario.py`; corrigir qualquer regressão, documentar logs/SHAs e obter revisão independente dos guards em claim/preflight/acknowledge. Validar interoperabilidade de workers e fronteira distribuída somente em laboratório autorizado. O PR #86 permanece DRAFT e NO-GO E2E.

## Incremento Morpheus — regressões concorrentes da quota local (24/10/2026)

**Base conferida antes da edição:** PR #86 DRAFT, branch `morpheus/pilot-flow-20261024`, HEAD pai `4b70ef1387dad9466c35635ab619a2cf7ef1f105`, tree base `28fddf872a2e42890efb676f7c404d72b8d934db`. Escopo reservado na issue #46, comentário 6381926140. Revisão independente original: `c49becc345c5a830dc85fdb10a86433497a9d809` (branch `review/morpheus-contact-quota-20261024`), registrada no PR #86. Sem tocar runtime ou frentes de Skynet e Trinity.

**Entrega:** incorporado exatamente o teste de concorrência já preparado na revisão, arquivo `nexus_integrado/tests/test_contact_budget_concurrency_review.py` (Git blob `156a7406aa754c162d589fd0fa7cb87332c7ba01`). Ele verifica (1) duas ofertas distintas para paciente/dia/quota 1 em conexões SQLite independentes, apenas uma reserva; (2) replay paralelo da mesma oferta, duas respostas idempotentes e um lançamento; (3) transação revertida não consome a quota e a disputa subsequente respeita o limite. Não há alteração de código de aplicação, provedor, rota ou migração. O arquivo não existia no HEAD pai.

**Validação executada nesta rodada:** fontes materializadas a partir de `fetch_file` no GitHub conectado: `nexus_adaptacao/pilot_contact_policy.py` do HEAD pai, blob `cc6ab46a489430d2f821f663905ca14a2e808f59`, e teste do review, blob `156a7406aa754c162d589fd0fa7cb87332c7ba01`. `git hash-object` local retornou esses dois valores exatos. Python 3.13.5: `cd /mnt/data/nexus_morpheus_local && PYTHONPATH=. python -m unittest discover -s tests -p test_contact_budget_concurrency_review.py -v` → **3/3 PASS**, nenhum erro/falha. SQLite com duas conexões, transações `BEGIN IMMEDIATE`, sem servidor externo. O revisor executou historicamente **16/16** nos três módulos e cenário `pilot_flow_scenario.py` na base `4b70ef1387dad9466c35635ab619a2cf7ef1f105`, reportados em `c49becc`; **não** são novas execuções desta rodada e não se somam aos 3/3.

**Limitações e próximo passo:** o shell continua sem resolução DNS para `github.com` (falha real em `git ls-remote`); não houve checkout integral nem reexecução dos testes de outbox/cenário neste ambiente, CI ou integração real. A adoção dos testes por Git tree preserva exatamente o conteúdo previamente avaliado pelo revisor; não demonstra lock entre CREATE e CHANGE, multiworker PostgreSQL, aceite autenticado por WhatsApp, entrega de mensagem, agenda oficial ou P1–P8. Na próxima execução, buscar checkout materializado da composição e executar o módulo `test_pilot_contact_policy_outbox.py` ou corrigir falha concreta; dependências externas continuam NO-GO até evidência. Não houve merge, deploy, mensagens reais, credenciais ou custos.



## Incremento Morpheus — validação defensiva no acknowledge do outbox LOCAL (24/10/2026)

**Origem/custódia:** PR #86 DRAFT, branch `morpheus/pilot-flow-20261024`,
HEAD de origem `42380b3144db5fa24bc0c626f198c161bd5fc30b`.
Reserva na issue #46, [comentário 6382462804](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6382462804).
Issues #46, #47, #78, #79 examinadas antes da edição. Alterados apenas
`nexus_integrado/nexus_adaptacao/cascade_outbox.py` e
`nexus_integrado/tests/test_pilot_contact_policy_outbox.py`, exclusivos da
frente de preparação Morpheus; Skynet e Trinity intocados.

**Lacuna reproduzida (API interna direta, não WhatsApp):**
`CascadeEngine.acknowledge_handoff` já chama a reconciliação da cascata, mas
a primitiva `CascadeOutbox.acknowledge` não verificava se o paciente ainda
autorizava contatos ou se a oferta ainda possuía um `cascade_jobs.status='prepared'`.
Um chamador direto dentro da transação podia deixar um lease `handed_off`
mesmo após revogação de contato ou invalidação do job. O risco é afirmar
handoff local indevido em uma futura composição de worker; **não** foi
observada mensagem enviada nem falha em provedor real.

**Correção publicada:**
- `6680886f921f06a9be451697eeb148c032666f54` —
  revalidação de preferência atual e job preparado dentro da mesma transação,
  antes de marcar o handoff local. Blob de `cascade_outbox.py`:
  `49e3e9853dd636f830bb6c9d4726899ec5f3f985` →
  `4dc21070c2cecf0d69357f02d5a1057feb7ecc08`.
- `d3132c793c9d56e2bced8a92e7e8d96ed3f5eb94` —
  dois testes de regressão acrescentados à suíte integrada já existente;
  blob de `test_pilot_contact_policy_outbox.py`:
  `a0e9d17e93a1a22333f53b523ba53751b2191b9d` →
  `de11922212e7daccf590f35e5fcd7a9a1091c4cd`.
  Os testes tentam reconhecer handoff após revogação ou mudança do job,
  verificam rejeição e preservação do estado `leased`.

**Execução REAL desta rodada (Python 3.13.5, apenas método de origem
transcrito literalmente + SQLite mínimo, não é execução da suíte integrada):**
```bash
git ls-remote https://github.com/lucaspersonaljundiai-blip/nexus-agente.git refs/heads/morpheus/pilot-flow-20261024
# FALHA: Could not resolve host github.com (terminal sem checkout)
python /mnt/data/repro_direct_ack.py
# BEFORE: revoked_consent => local_handoff_recorded (indesejado)
# BEFORE: obsolete_job => local_handoff_recorded (indesejado)
python /mnt/data/repro_direct_ack_guard.py
# AFTER: revoked_consent => REJECTED
# AFTER: obsolete_job => REJECTED
# AFTER: valid local handoff => PASS
python -m py_compile /mnt/data/repro_direct_ack_guard.py
# PASS
```
SHA-256 da reprodução local anterior:
`4b9db0c07a2c1fbf3e8101b04133cfc96814d2b0202c8507684fe6ad233eb381`;
da versão isolada corrigida:
`86f210e46edd6dc64c7d6592966014d54f3fb0d25739127a8d557bb8c71bc3ed`.
O teste isolado usa stub para `reserve_contact` (clínica sem opt-in),
logo **não substitui** a suíte do repositório: os **dois novos testes
integrados ainda não foram executados**. Os arquivos publicados foram
relidos do GitHub nos blobs declarados. Nenhuma CI, suíte geral, cenário
principal reexecutado, PostgreSQL real, Google, Meta ou WhatsApp.

**Próximo passo:** obter checkout completo e executar **somente**
`python -m unittest discover -s tests -p test_pilot_contact_policy_outbox.py -v`;
inspecionar eventual falha, corrigir se comprovada e realizar revisão
independente da alteração. Depois retomar a composição do cenário com
origem de mensagem autenticada e avisos ao responsável pelas frentes
respectivas. **P1–P8 continuam sem prova externa e NO-GO E2E.**
Quatro papéis fictícios de pacientes permanecem no cenário; escala humana
depende de decisão da coordenação e consentimento, sem convocação.
Nenhum merge, deploy, credencial, agenda real, contato externo ou custo.


## Incremento Morpheus — handoff direto respeita single-slot persistente (24/10/2026)

**Base fixa:** PR #86 DRAFT, branch `morpheus/pilot-flow-20261024`, HEAD inicial `4319ea634ece38e1f37b92af7ddd5c76954c5f0d`. Reserva **antes do código**: [issue #46/6382983265](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6382983265). Issues #46/#47/#78/#79 consultadas. Nenhuma alteração em Skynet, Trinity ou no ChangeStore do contrato paralelo.

**Defeito real e reprodução limitada:** no blob de origem de `cascade_outbox.py` (`4dc21070c2cecf0d69357f02d5a1057feb7ecc08`), `CascadeOutbox.reconcile` validava status/expiração/consentimento/job, mas ignorava o opt-in persistente `cascade_slot_policy`. Reproduzido em SQLite in-memory com **método reconcile transcrito literalmente** desse blob, oferta `initiator=nexus, option_ids=('d1','extra')`, `single_slot=1`, job preparado e autorização verdadeira: o status permaneceu **queued** indevidamente. O wrapper `CascadeEngine._reconcile` já defendia o fluxo público, mas o outbox direto ainda era vulnerável à omissão pelo futuro worker. O achado é **local**, não envio real.

**Correção publicada na própria branch/PR:**
- `5d30173040f81feaca7703173a8b3ed96accfec2`: `nexus_integrado/nexus_adaptacao/cascade_outbox.py` — helper `_menu_allowed` consulta a política persistida (sem confiar em flag antiga do worker); aplicado em `reconcile`, `preflight` e `acknowledge`. Não muda ofertas `patient`, clínicas sem opt-in ou menus unitários.
- `45e8a13633d7ba45685be114f627a53d51df793a`: `nexus_integrado/tests/test_pilot_contact_policy_outbox.py` — **três regressões de integração escritas mas ainda NÃO executadas**: `test_direct_claim_obsoletes_multislot_after_policy_opt_in`, `test_direct_preflight_rejects_multislot_after_policy_opt_in`, `test_direct_ack_rejects_multislot_after_policy_opt_in`.
- Git blobs pós-código: outbox `43189e8176aa968bc063553d35f1fe609b2bb32c`; testes `43154ecd26af0b96d928a3a9504275c107f1c0ec`. Compare do GitHub a partir de `4319ea6`: **ahead=2, behind=0**, só esses dois arquivos alterados antes deste checkpoint.

**Validações realmente realizadas:** checkout integral **não disponível** no container; `git ls-remote https://github.com/lucaspersonaljundiai-blip/nexus-agente.git` falhou por DNS (`Could not resolve host: github.com`). Fonte e blobs foram lidos via conector GitHub do SHA fixo, não reconstruídos de backup.
- `python /mnt/data/morpheus_repro.py`: **reprodução pré-correção** sobre método real transcrito, status `queued` para multivaga automática com política estrita.
- `python -m py_compile /mnt/data/morpheus_repro_after.py && python /mnt/data/morpheus_repro_after.py`: **4/4 verificações locais SQLite PASS** em método `reconcile` e helper extraídos da correção: multivaga automática com opt-in → `obsolete`; menu unitário com opt-in → `queued`; multivaga sem opt-in → `queued`; multivaga com `initiator=patient` → `queued`. **Micro-reprodução isolada, NÃO suíte integrada do repositório**.
- Conferência via conector GitHub: import, três guardas e nomes de regressões presentes nos blobs publicados. **NÃO executados:** os três novos testes integrados; módulos completos/CI, suite ampla, PostgreSQL real, WhatsApp, Google Calendar, autenticação de intenção ou E2E. Nenhuma falsa promoção de prontidão.

**Limitações arquiteturais:** este guard protege somente a primitiva *local* SQLite; não oferece exclusão transacional no calendário real nem comprovação de consentimento autêntico, mensagem enviada/entregue ou aceite explícito. Lease anterior ao opt-in não deverá ser entregue em preflight/ack; em modo estrito de incerteza, a conciliação pode quarentenar em vez de marcar obsolete. A origem `patient` continua entrada interna confiável, sem autenticação WhatsApp.

**Próximo passo preciso:** obter checkout integral do HEAD desta branch; executar **somente** `cd nexus_integrado && PYTHONPATH=. python -m unittest discover -s tests -p test_pilot_contact_policy_outbox.py -v`; resolver qualquer falha concreta; reavaliar cenário local apenas se houver mudança semântica. Solicitar revisão independente da guarda direta. P1–P8 continuam **NO-GO E2E**. Quatro papéis sintéticos de pacientes mantidos, composição humana pendente. Sem merge, deploy, alterações em agenda real, credenciais, mensagens, destinatários ou custos.


## Incremento Morpheus — quota diária inclui retry transdiário do mesmo convite (24/10/2026)

**Origem fixada:** PR #86 DRAFT, branch `morpheus/pilot-flow-20261024`, HEAD antes das edições `d9e89d331046a463390e4af5ad352320a35832ef`. Reserva prévia em [#46/6383543491](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6383543491). Issues #46, #47, #78, #79 consultadas. Nenhuma alteração em código Skynet/Trinity ou contrato ChangeStore.

**Defeito reproduzido no helper real, blob anterior `cc6ab46a489430d2f821f663905ca14a2e808f59`:** clínica opt-in quota=1 e fuso America/Sao_Paulo. Oferta A reservada 02/05/2031 às 23h50; oferta B para o mesmo paciente reservada 03/05 às 00h01. `reserve_contact` retornava `True` para replay da A em 03/05, mesmo após B consumir o único contato admissível no dia. O registro histórico de A ainda marcava somente 02/05. Isto é lacuna da autorização **local** para tentar um convite, não evidência de envio real.

**Correção publicada:** `7a6fd93ae3fc5c4b7e69f7b378382e508b291135` (helper) e `eb37df6605a81e414d5a9c2d15dd46ba792f02bd` (três regressões). `pilot_contact_policy.py` acrescenta tabela SQLite aditiva `cascade_contact_retries_by_day` (clinic_id,offer_id,local_day), sem apagar/mover o registro original, e passa a computar reservas originais + replays transdiários na quota do dia. Replay da mesma oferta no mesmo dia continua idempotente, também após reinício; se outra oferta já consumiu o limite, o replay do dia seguinte fica negado. A reserva adicional usa a transação do chamador e pode ser revertida por rollback. Não é contador de mensagens físicas, não existe trava externa de Meta e não migra banco PostgreSQL.

**Validação efetivamente executada (somente helper real hash-verificado + teste correspondente, SQLite local, Python neste ambiente):**
```bash
cd /mnt/data/nexus_morpheus_local
git hash-object nexus_adaptacao/pilot_contact_policy.py tests/test_pilot_contact_policy_sqlite.py
# 033d4306f5be1410f5d70b9650f60294993c398a
# 0c1e169f7db8d1f606a9bb66b98324e711440d78
PYTHONPATH=. python -m unittest discover -s tests -p test_pilot_contact_policy_sqlite.py -v
# 13/13 PASS, 0 errors/failures/skips, 3 regressões novas
python -m py_compile nexus_adaptacao/pilot_contact_policy.py tests/test_pilot_contact_policy_sqlite.py
# PASS
```
Os dois blobs Git dos arquivos testados correspondem exatamente aos objetos publicados no PR. **Não executados nesta rodada:** suíte `test_pilot_contact_policy_outbox.py`/CascadeEngine, cenário principal completo, CI, PostgreSQL real, Calendar/WhatsApp, migração ou qualquer teste E2E. `github.com` continua indisponível por DNS no terminal; as fontes desta mudança vieram do conector GitHub com blob inicial conferido, não de backup. A reprodução pré-correção e o pós-correção rodaram em SQLite com horários fictícios, sem rede. Resultados históricos de reviews anteriores não foram somados.

**Impacto e limites:** corrige a possibilidade de duas permissões locais distintas no mesmo dia (uma oferta nova e um replay do dia anterior) após alteração de data local. Uma tentativa autorizada pode não gerar mensagem; a política atual contabiliza **uma autorização por oferta por dia**, não cada retry físico. Mesmo com este guard, outro worker sem a política ou um provedor externo não está travado. Verificar compatibilidade de schema dos workers antes de qualquer ambiente compartilhado; não aplicar migração sem revisão.

**Próximo passo concreto:** com checkout completo do HEAD acima, executar somente `PYTHONPATH=.:tests python -m unittest -v test_pilot_contact_policy_outbox` e o cenário offline se necessário; obter review independente da nova tabela e da fronteira de retries, conferir logs e portar evidência para a matriz. Permanecem **NO-GO E2E** os gates P1–P8 e #47 (0/10 comprovados integralmente), identidade/aceite no WhatsApp, confirmação oficial antes de mensagem final e visibilidade real ao responsável. Quatro papéis fictícios de pacientes seguem; número de pessoas efetivas e consentimentos continuam pendentes. Sem merge, deploy, pagamentos, dados reais ou mensagens.


## Incremento 24/10/2026 — integridade fail-closed da fixture sintética (Morpheus)

**Escopo e origem:** reserva [#46/6384120013](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6384120013), [PR #86 DRAFT](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/86), branch morpheus/pilot-flow-20261024. HEAD inicial bcf5d1d0e13c1d4a8911efb4da2406d6e99eea30. Commits 1e318d760c56c539cdf4732b5cb1019169f28dfd (contrato), f20449b9998d1cff028e504d111994855caf33d9 (newline), e42a42488b794f934bcf6477a4cdd8ff89303300 (testes), c8956ea34bcb446d15f8e109f22c13f7ec0d8c4f (ligação ao runner). O commit deste adendo completa o checkpoint.

**Lacuna da fonte real:** PilotLab carregava JSON e criava SQLite sem verificar synthetic_only nem política declarada. run() relatava synthetic_only=True literalmente e publicava policy da fixture mesmo que a configuração do motor fosse outra; portanto uma fixture alterada podia gerar relatório enganoso. Achado por leitura do código, não falha observada em sistemas reais.

**Mudança:** novo nexus_integrado/pilot_fixture_contract.py, invocado no PilotLab.__init__ ANTES de DurableAgenda.create. Exige schema v1, synthetic_only=True, política demonstrativa exata (uma antecipação automática/consulta, duas/cadeia, espera primeiro, single-slot, TTL 20 min), quatro papéis fictícios Ana/Bruno/Carla/Diego, H1/H2/H3 não sobrepostos, serviço/duração 30 min, limites de preferência e timestamps com offset coerente com timezone clínica. Fixture fora do contrato falha antes de criar agenda SQLite. A fixture original não mudou.

**Testes executados (Python 3.13.5):** diretório mínimo com os dois novos arquivos Python e a fixture original real; comando PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p test_pilot_fixture_contract.py -v => **9/9 PASS**, zero falhas/erros/skips em 24/10/2026 12:21:06 UTC. Um caso aceita a fixture; oito rejeitam flag falsa, política alterada, papel duplicado, paciente da espera com consulta inicial, sobreposição, offset incorreto, horário passado e serviço com duração errada. python -m py_compile pilot_fixture_contract.py tests/test_pilot_fixture_contract.py => PASS.

**Hashes Git local=remoto:** fixture 248f750e88da3486a817da973ffec5398a7daca2; helper a8be9a0ec7127e271c3b05b77c03ca9edf23e6c9; teste c14fcd166c9477f4b99965ee3fb5cdf1bd4a25e4. Runner publicado blob 6dd84e2692e19d34338ffd8d2a5c511554e4d706: leitura remota confirmou import e validação antes de criação SQLite. O runner completo, CI, testes PostgreSQL, WhatsApp e Calendar NÃO foram executados nesta rodada: git ls-remote falhou por DNS github.com e não existe checkout integral local. Não somar 9 aos 13 testes antigos da quota como suíte única.

**Limites:** somente preparo/contrato offline; não modifica engines, pontes, SQLite operacional, SQL PG, Meta, OAuth, Google, ChangeStore, Render ou código Skynet/Trinity. A flag sintética não autentica pessoas nem consentimento. Permanecem quatro papéis de pacientes no teste; distribuição humana e consentimentos ainda pendentes, sem convocações. P1–P8 continuam sem prova externa, NO-GO. Sem merge, deploy, envio, agenda real ou custos.

**Próximo passo:** em checkout completo deste HEAD: cd nexus_integrado && PYTHONPATH=.:tests python -m unittest -v test_pilot_fixture_contract && python pilot_flow_scenario.py; verificar passed_offline e obter revisão independente. Pedido autenticado do paciente, escrita comprovada na agenda oficial e aviso ao responsável dependem das respectivas frentes; o contrato da fixture não os implementa.
