# NEXUS — escolha de formato e preparação da operação

## Estado desta entrega

**A versão validada está publicada nos dois serviços, e a migração do banco
de teste preservou todos os registros conferidos. A operação com pacientes
reais ainda não está liberada.** O gate PostgreSQL passou em 20/11/2026, às
21h09 de Brasília; a migração foi conferida às 21h18 e a auditoria após a
publicação, às 21h22. Os dois serviços estão LIVE no commit
`bd59c891ba2e45312d3ff4f35720a52768a1789f`.

O modo de voz completo e a escolha inicial de formato V2 continuam
desativados. O atendimento já concluído permanece V1, sem reinício nem
inserção retroativa da pergunta sobre áudio ou texto.

Como referência histórica, em 20/11/2026, às 19h47 de Brasília, os dois
serviços Render estavam LIVE no commit
`f6be6a04e6bcce5a8b2479b1775ca2532228de08`. O registro do worker naquele
momento indicava `NEEDS_REOFFER`: o teste aguardava nova oferta de horários.
Esse registro não comprova um agendamento novo nem conclusão do teste físico.

## Escopo definido por Lucas

Em 20/11/2026, Lucas escolheu **Clínica fictícia Lucas** e confirmou que ela é
uma **clínica odontológica**. Esta etapa é a demonstração fictícia do NEXUS,
com a linha e a agenda de testes já existentes. Dados de uma clínica real
não são condição para continuar esta demonstração.

O texto da nova abertura V2 identifica a NIA como assistente virtual da
Clínica fictícia Lucas e pergunta o formato de atendimento antes do motivo
da consulta. A imagem e o áudio original aprovado permanecem os mesmos.
Essa identificação está no código publicado, mas a ativação de novos
questionários V2 ainda depende da prontidão de voz registrada abaixo.
Após a identificação odontológica, **90 testes focados passaram**, incluindo
protocolo antigo, escolha de formato, questionário por voz e autoridade dos
áudios aprovados. Não houve envio ou implantação nessa validação local.

## O que foi preparado

- Um questionário novo, versionado, começa pelo áudio original de abertura e,
  após a entrega autenticada, mostra a imagem da NIA e os botões **Por áudio /
  Por texto**. A preferência é mantida até a sessão. Os atendimentos antigos
  não recebem uma preferência inventada nem são reiniciados.
- As respostas por voz do questionário são vinculadas à pergunta atual e ao
  evento original assinado do WhatsApp. A interpretação fica registrada;
  confirmação e correção continuam sendo ações separadas.
- O áudio original de “não entendi” é preservado. Reinícios e callbacks
  repetidos não autorizam novo envio ou nova interpretação da mesma entrada.
- Imagem, áudio e suas tentativas possuem registros próprios. A imagem só
  segue depois da entrega autenticada do áudio. Resultado incerto bloqueia o
  avanço, inclusive quando pertence a uma revisão anterior da conversa.
- A oferta de horários e a aprovação do profissional conservam suas etapas
  distintas. A preferência de áudio do paciente não vale como preferência
  ou aprovação do profissional.

## O que ainda impede a operação real

### Voz completa

Os 11 arquivos fixos foram verificados, incluindo a abertura e o fallback
aprovados. Faltam as narrações aprovadas das confirmações variáveis e dos
horários. O catálogo não aprova automaticamente a voz sintética antiga.

Além disso, a seleção e a confirmação **faladas depois do questionário** ainda
precisam ser integradas ao protocolo de agendamento e às suas provas. Os
testes atuais não comprovam uma conversa inteira de agendamento por voz.
O carregamento e a capacidade do reconhecedor local no worker atual também
precisam de verificação real. Por isso `readiness().ready` permanece falso e
`NEXUS_V8_INTAKE_MODE_ENABLED` deve continuar desativado.

Lucas identificou o serviço pelo print: **GeraMaker**, com **Patrícia**
selecionada. O identificador técnico da voz e seus ajustes ainda precisam ser
conferidos na conta. O navegador disponível apresentou a tela de entrada;
o acesso à conta e à integração ainda não foi confirmado.

A documentação oficial oferece geração de narração por MCP, em beta,
condicionada à liberação da conta e à credencial própria. Essa é uma rota
candidata para as falas variáveis, ainda sem teste autenticado no projeto.
Os áudios originais permanecem preservados; não foram gastos créditos,
criadas credenciais ou contratados serviços nesta identificação.

Referência: [Servidor MCP do GeraMaker](https://www.geramaker.com.br/documentacao/mcp).
Evidência: `docs/NIA_GERAMAKER_20261120.json`.

Lucas autorizou explicitamente continuar o login pelo Google com a resposta
“Sim”. A tentativa seguinte de observar a página foi novamente rejeitada pela
revisão automática de origem do navegador. O login não foi confirmado; o
bloqueio é da revisão do navegador, sem evidência de rejeição pelo GeraMaker
ou de senha incorreta. Não serão feitas tentativas indiretas de acesso.

A alternativa que não depende desse login é receber de Lucas um MP3 gerado
no GeraMaker com Patrícia para a primeira revisão ainda sem narração aprovada:
“Você escolheu avaliação. Confirme ou corrija a sua resposta.” O texto canônico
foi identificado, mas o áudio não foi gerado, cotado ou aprovado. Essa amostra
permite verificar uma etapa, não libera sozinha o atendimento inteiro por voz.
Nenhum crédito foi gasto, arquivo de áudio alterado ou mensagem enviada nesta
tentativa. O catálogo de narrações aprovadas continua inalterado.

**Prioridade definida por Lucas:** “Continue depois a gente vê isso”. O acesso
ao fornecedor e a amostra de voz ficam adiados. A validação PostgreSQL, a
migração compatível e a publicação avançaram sem depender de um MP3 enviado
por Lucas. O modo de voz completo permanece desativado.

### Clínica e atendimento real

A demonstração usa a **Clínica fictícia Lucas — Odontologia**. Para uma futura
operação com pacientes reais, ainda será necessário definir a clínica real,
seu WhatsApp comercial, destinatário profissional, agenda de produção,
serviços/durações e expediente. Esses dados não bloqueiam o teste fictício.

O programa atual fixa um único participante e uma sessão de teste. A produção
exige roteamento por paciente, vínculo independente do profissional e agenda
configurada. Cancelamento, remarcação e resumo ao profissional possuem bases
anteriores, mas ainda precisam ser integrados à origem real das reservas V8.
O relatório independente detalha essas diferenças; remover os rótulos de teste
não realiza essa integração.

## Evidência e limites

A evidência reproduzível está em `docs/evidence/v8_mode_local_gate_20261120.json`:
**403 testes aprovados, zero falhas e 46 testes PostgreSQL não executados no
ambiente local**. Os testes não executados não contam como aprovação.
Os testes usam portas em memória, respostas HTTP
simuladas e envelopes assinados de teste; não comprovam entrega física no
WhatsApp, qualidade perceptiva da voz, carga real ou sucesso de reserva real.

Os testes de banco usam somente o banco existente `v7_disposable` e devem ser
executados em sequência, pois o setup limpa apenas esse ambiente descartável.
O gate real posterior executou os 13 testes selecionados de intake e modo;
seu resultado está registrado separadamente abaixo. Isso não transforma os
demais testes PostgreSQL não executados no gate local em testes aprovados.

### Validação real de banco nesta entrega

#### Tentativa anterior — registro histórico

O código foi salvo e os 27 arquivos conferidos pelo hash no commit
`62d0a430bd2fb6f6fc5ad87e6743564e7b3aa0d1`.
No Web Shell do worker, foi criada uma cópia de trabalho temporária para
executar os sete testes antigos de intake e os seis novos de modo somente
em `v7_disposable`. A busca do commit privado pediu autenticação GitHub e
terminou por timeout. A alternativa com o remoto já configurado foi verificada:
o checkout do serviço não possui `remote.origin.url`.

**Nessa tentativa anterior, os 13 testes de banco não chegaram a iniciar.**
Nenhuma credencial foi digitada, nenhuma migração foi aplicada e nenhum
privilégio foi alterado.
O registro está em `docs/evidence/v8_mode_remote_gate_20261120.json`.
O acesso ao código para a verificação isolada era o bloqueio dessa tentativa.
O registro do worker às 19h55 de Brasília ainda indicava `NEEDS_REOFFER`, sem
implantação desta nova versão naquele momento. Esse bloqueio foi superado
para o gate isolado descrito a seguir.

#### Gate concluído — 20/11/2026, 21h09 de Brasília

**Os 13 testes reais de PostgreSQL passaram: 13 executados, zero falhas,
zero erros e zero testes ignorados.** Foram executados os sete testes de
`FreshIntakeStorePgTests` e os seis de `FreshIntakeModePgTests`, somente no
banco existente `v7_disposable`, com o código verificado para o commit
`37bf709a0b6aedc79ce25b90074d959c6229d670`.

O resultado foi registrado em `2026-11-21T00:09:24.551905+00:00`, equivalente
a 20/11/2026, às 21h09 de Brasília. O relatório integral está em
`docs/evidence/v8_mode_pg_gate_20261120.json`, com SHA-256
`7f755f855f74f083e7e87f77aa6c448380547e77d709247e0662ec7c58ff87fb`.

O gate aprovou os cenários de preservação da sessão antiga `BOOKED`, do
histórico e dos recibos; limites de escrita do runtime; escolha de formato e
promoção pelo owner; provas de voz imutáveis; e recibos de áudio de tentativa
única. O relatório registra zero chamadas a provedores, nenhum uso do banco
de produção e nenhuma criação de role. Não houve envio físico ao WhatsApp
nem criação de reserva no Calendar por esses testes.

O cenário de reaplicação confirma a preservação após repetir a migração na
fixture. A primeira aplicação sobre o banco operacional de teste foi
verificada separadamente, conforme o registro abaixo.

### Migração aplicada — 20/11/2026, conferida às 21h18 de Brasília

Os dois serviços foram publicados primeiro na revisão de compatibilidade
`ab97f021dc84e1ff935f82121b8ba3f3504f57a2`. O worker ficou LIVE às 21h13 e
o receptor às 21h16. Essa revisão conserva o fluxo anterior e inclui apenas
o reconhecimento da leitura restrita do diário de áudios, a migração inerte
e seu runner explícito. Passaram 17 testes de permissões e 12 testes do runner.

O `PLAN` retornou `PLAN_READY`, sem alterações. Uma única execução de
`APPLY` retornou `APPLIED`, com `committed: true`. As quantidades e os hashes
de todos os registros das dez tabelas V8 conferidas permaneceram idênticos.
A sessão anterior continua `BOOKED`, geração 1, revisão 12; a atual continua
`NEEDS_REOFFER`, geração 1, revisão 2. As novas tabelas ficaram vazias e o
modo de voz permaneceu desativado. Não houve reinício de atendimento,
geração de áudio ou envio de mensagem pelo runner.

Evidência integral: `docs/evidence/v8_mode_migration_20261120.json`.
O runner não executa automaticamente na inicialização e não repete um commit
com resultado incerto. A aplicação usou a conexão privada já existente;
nenhum acesso externo ao PostgreSQL foi aberto.

### Publicação e auditoria concluídas — 20/11/2026, 21h22 de Brasília

**Rollout técnico concluído.** O worker e o receptor estão LIVE em
`bd59c891ba2e45312d3ff4f35720a52768a1789f`, desde 21h20. A nova instância do
worker registrou `V8_SESSION_NEEDS_REOFFER`. A instância anterior registrou
`V8_SESSION_SUPERVISOR_STOPPED` às 21h22; a exclusão entre workers permaneceu
ativa durante a sobreposição da publicação.

A auditoria executada na nova instância, em transação somente de leitura,
conferiu o schema instalado e repetiu os fingerprints das dez tabelas: todos
continuam iguais aos anteriores à migração. O intake está `COMPLETE`, V1,
revisão 8. A sessão anterior continua `BOOKED`, revisão 12; a atual continua
`NEEDS_REOFFER`, revisão 2. Ambas conservam a geração 1 e `audio_enabled=false`.
Há um único claim `CONFIRMED` e os três ciclos de execução estão `CLOSED`.

Os diários conservam 7 saídas de intake e 11 de sessão, todas `ACCEPTED`, sem
novas saídas `ATTEMPTED` ou `UNKNOWN`. As tabelas de áudio e voz continuam
vazias. O runtime tem apenas o novo `SELECT` na tabela de áudios, sem `INSERT`
nela nem `SELECT` na tabela de provas de voz. As flags de sessão, imagem e
intake fresco permanecem ativas, e `NEXUS_V8_INTAKE_MODE_ENABLED` permanece
desativado. A consulta dos logs de inicialização não encontrou os estados de
erro de configuração, reconexão de banco, revisão privada ou áudio indisponível.

Evidência: `docs/evidence/v8_mode_rollout_20261120.json`. A conferência não
produziu chamadas a provedores nem escritas no banco. Não houve novo teste
físico de callback do WhatsApp: a próxima mensagem real deve confirmar esse
caminho, sem fabricar eventos para obter um resultado positivo.

O próximo avanço do teste de agendamento depende de uma ação real de Lucas
no WhatsApp para renovar os horários. Seleção, confirmação e aprovação do
profissional de teste continuam separadas e precisam de suas próprias ações.
Essa etapa não depende de retomar o login do GeraMaker.

Uma eventual reversão de código deve usar a revisão de compatibilidade
`ab97f021dc84e1ff935f82121b8ba3f3504f57a2`, pois o verificador antigo rejeita
a leitura da nova tabela. Não apagar o schema nem repetir as migrações para
desfazer uma publicação.

## Ordem obrigatória de implantação

Não aplicar a migração completa deixando indefinidamente o código antigo em
execução. O antigo verificador de privilégios rejeita a nova permissão de
leitura da tabela de áudios; o código novo, por sua vez, depende da nova coluna
e dessa tabela mesmo com o modo desativado.

1. Validar a migração e as restrições no banco descartável.
2. Publicar primeiro uma revisão de compatibilidade que apenas reconheça a
   permissão restrita de leitura da tabela de áudios, sem exigir o novo schema.
3. Aplicar `v8_intake_mode.sql` por último, depois de `v8_fresh_intake.sql`.
   Reaplicar a migração antiga depois da nova substitui a regra de promoção;
   nesse caso a migração de modo precisa ser reaplicada por último.
4. Publicar o código dependente do novo schema e conferir o serviço e o
   histórico. Não habilitar o modo enquanto a prontidão de voz estiver falsa.
5. Depois das integrações e dos dados da clínica, executar um novo teste
   físico completo antes de liberar pacientes reais.

Esta preparação não autoriza reduzir privilégios de validação, abrir o banco
à internet, reutilizar confirmações antigas ou marcar sucesso sem os recibos
correspondentes.
