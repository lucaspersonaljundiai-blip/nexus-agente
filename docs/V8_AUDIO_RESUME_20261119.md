# V8 — abertura gravada e retomada do questionário

Esta alteração parte do código publicado b547111 e preserva a rodada encerrada
nia-v6-v7-v8-20261119123938. Não representa conclusão de todas as funcionalidades V8.

## Gravações

O carregamento V8 usa os arquivos fornecidos por Lucas, sem alteração de bytes:

- Abertura com volume reduzido: 301235 bytes, SHA-256
  `66fc530270087d83442a749197edfaf645044a696f99f4ea5fdc14db11f47e3f`.
- Não entendi o áudio: 88692 bytes, SHA-256
  `73b51a99c87d795c519dcf486d7d851a18adf7d49fe0b5e3b3fff31bd752d973`.

O manifesto V8 tem hash fixado no carregador. `Message.recording` distingue a
gravação do texto sintetizado e integra o digest persistido quando presente.
Os hashes de mensagens antigas sem esse campo continuam iguais. O carregador
V7 padrão mantém seus dez ativos. O uploader exige seleção explícita V8,
verifica a linha existente e não envia mensagens de WhatsApp.

A abertura aguarda confirmação de entrega antes da imagem e dos botões.
O áudio de incompreensão preserva a pergunta/revisão atual; não reinicia o
questionário. A escolha Por texto continua preservada. Revisões dinâmicas
ainda usam a síntese anterior e não devem ser apresentadas como voz aprovada.

A conferência da abertura pelo reconhecedor local já instalado produziu uma
transcrição completa, dentro do prazo, incluindo o aviso de que a consulta só
será confirmada depois do aceite do profissional. Por isso, o texto da escolha
de modo não repete esse aviso. A exceção histórica de pular a abertura mantém
o aviso por texto; ela não é ativada pela retomada nem pelo novo teste.

## Retomada privada

Antes de START, o operador obtém por leitura um descritor exato da conversa
concluída: run, revisão e hash do estado. O driver exige autorização privada
explícita e o descritor completo. A transferência ocorre depois do START de
uma nova rodada e substitui a criação de uma conversa de boas-vindas.

A origem precisa estar CLOSED, ready, com abertura real entregue e confirmação
final autenticada no inbox. Clínica, remetente e agenda devem coincidir. Não
pode haver oferta, reserva, lease ativo ou saída incerta na origem. O novo
destino deve estar vazio e manter pelo menos seis minutos úteis de janela.

Uma transação cria a conversa de destino com as respostas finais e o modo
escolhido, junto da proveniência. Nenhum greeting, aprovação médica, oferta,
recibo ou identificador do provedor é copiado. A origem fica intacta. Cada
origem só pode ser transferida uma vez; não se encadeiam retomadas nesta versão.
Commit incerto encerra o driver sem reenvio automático e exige reconciliação.

A migration `v8_resume.sql` é uma etapa explícita do owner. O runtime tem
somente SELECT e INSERT na proveniência; a validação de conexão reconhece esse
par exato e rejeita permissões extras. Não há DDL na importação, no webhook
ou em START. O aviso de retomada aparece antes da consulta de disponibilidade,
respeitando texto ou áudio antes do texto conforme a preferência preservada.

## Validação e limites

Os testes locais cobrem arquivos reais e hashes, ausência de TTS na abertura,
compatibilidade V7, integração da retomada, ordem dos avisos, descritor estrito,
incerteza sem retry, autorização médica e a allowlist de permissões. A suíte
PostgreSQL usa exclusivamente `v7_disposable`. Pode receber credenciais
separadas de owner e runtime por variáveis privadas para não conceder o papel
runtime ao owner apenas para testes. As suítes que truncam fixtures devem
rodar sequencialmente.

Na cópia isolada dos 23 arquivos do commit d849e960, todos os 112 testes
passaram em 130,921 segundos, sem skips, incluindo 40 cenários PostgreSQL.
O banco descartável foi criado no servidor existente, sem nova instância e
sem abrir firewall. Foram usadas as identidades existentes de owner e runtime,
em conexões separadas; não se concedeu o papel runtime ao owner.

A inspeção somente leitura da conversa real confirmou a elegibilidade da
origem encerrada, revisão 21, hash canônico
`ae62661d7780591ea2178776614192ce5e4d3bbd33a07ea52fda40a38d8ff2b9`.
Essa inspeção não transferiu respostas, abriu rodada ou enviou mensagem.

Após conferir o áudio, o ajuste do aviso duplicado recebeu sua própria
verificação de regressão. Publicação e entrega real devem ser registradas
separadamente; testes não são prova de WhatsApp entregue.
Seleção de dia e horário em duas etapas, escolha de horário por voz, timbre
das revisões dinâmicas, operação contínua e briefing automático T−10 continuam
pendentes. A tentativa do novo módulo dia/horário recebeu bloqueio de filtro
de conteúdo sem motivo específico; não foi repetida por outro agente ou rota.

## Publicação observada

O commit aaf81d6a85f085b5db6744b052ea10502c828f4b está LIVE nos dois serviços
existentes: worker às 11h03min59s e receptor às 11h06min42s de Brasília, em
19/11/2026. O registro de estabilização contém os identificadores dos deploys.

A migration de retomada recebeu COMMIT confirmado, sem rodadas ativas. A
conexão real do runtime passou com SELECT+INSERT somente na proveniência.
O uploader V8 confirmou os 12 ativos (imagem e 11 áudios); onze já estavam
prontos, incluindo a abertura aprovada, e somente o fallback exigiu novo upload.
Nenhuma mensagem WhatsApp foi enviada por esse comando.

A leitura posterior do estado publicado confirmou elegibilidade e hash original
inalterados, ambas as gravações READY, nenhuma retomada consumida e nenhuma
rodada ativa. CREATE e refresh continuaram desautorizados. A etapa de horários
não foi executada nesta publicação, e nenhuma reserva foi criada.

A próxima rodada preserva Por texto. Precisa de interação imediata: a janela
continua contando desde a abertura e a transferência consome a origem no seu
COMMIT, antes do aviso. Não há encadeamento ou repetição automática da retomada
se uma falha posterior ocorrer. A oferta atual dura cinco minutos; coordenar o
teste antes de abrir a rodada e revalidar as credenciais pelo fluxo original.

