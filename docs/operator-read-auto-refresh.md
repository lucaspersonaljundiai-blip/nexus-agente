# Renovacao automatica de READ na interface do operador

Quando o access token salvo expira, a verificacao de leitura deixava de funcionar
apesar de existir consentimento continuo e refresh token valido. A nova opcao
renova o token quando uma consulta autorizada precisa dele, no mesmo processo
WEB. Nao cria cron, worker, banco, disco, novo consentimento ou escopo Google.

## Comportamento e limites

`NEXUS_GOOGLE_READ_REFRESH_ENABLED=1` habilita somente a factory da interface
`/operator/calendar/read/check`. O padrao permanece desligado. A composicao
recusa ativacao simultanea de `NEXUS_OPERATOR_PILOT_REFRESH_ENABLED=1`.
O reader do piloto, delegacoes de servico, WRITE e supervisor START continuam
com seu comportamento anterior.

A fonte consulta somente o grant cifrado existente, usando a conta runtime
restrita. Confere AEAD, binding, escopos exatos, ausencia de enrollment locks,
fence encerrada/ausente e ausencia de operacoes de refresh. Confere que runtime
nao e proprietario/membro do proprietario nem pode atualizar/apagar os tokens.
Durante a leitura/renovacao nao executa UPDATE, DDL ou GRANT e nao usa senha
administrativa. As tabelas de fence/operations e permissoes SELECT precisam
existir previamente; se ausentes, a fonte falha fechada. Provisionamento e
revisao de ACLs sao uma etapa administrativa separada.

Sessao e policy atuais sao revalidadas antes/depois da leitura da fonte e do
POST de renovacao. Cada pagina de Calendar repete sessao, policy e fonte/fence.
Alteracao detectada descarta o resultado. Essas verificacoes nao constituem
lease atomico com o provedor; revogacao ainda pode concorrer com uma requisicao.

Somente access token e prazo ficam em cache na memoria do worker, vinculados ao
envelope cifrado original. O refresh token continua no armazenamento cifrado
existente. Renovacao dos certificados/backend OAuth preserva a instancia e seus
bloqueios; nova configuracao/reinicio descarta essa memoria. O host existente
exige um worker, duas threads, sem preload. Concorrencia no processo compartilha
uma unica tentativa por binding; nao ha exclusao entre processos distintos
durante rollout. O grant Google normal e reutilizavel.

O transporte faz um unico POST HTTPS para oauth2.googleapis.com/token, com TLS,
sem proxy, redirecionamento ou retry, timeout de socket e tamanho de resposta
limitado. Resposta com escopos diferentes ou ampliados e rejeitada. Falha ou
resultado incerto bloqueia novas tentativas para o envelope naquele processo.
Se Google retornar refresh token diferente, a leitura falha fechada; o novo
valor fica somente na memoria privada e exige reconciliacao antes de prosseguir.
Esse bloqueio nao sobrevive a restart e nao e reconciliacao duravel. Nao prometer
disponibilidade ininterrupta nem impossibilidade de repeticao apos restart.

O recurso nao renova a sessao pessoal do operador, nao contorna revogacao Google,
nao transforma tokens em permanentes e nao autoriza vagas ou agendamento. Conta
Google em modo de teste ou concessao limitada pode exigir novo consentimento.

## Publicacao delimitada

Validacao offline em 05/11/2026: 51 testes novos PASS (23 do cache e 28 dos
adaptadores/integracao), com dados ficticios, criptografia real e Google/SQL
simulados. O codigo final passou 140 testes focados/afetados em ambiente com
dependencias fixadas. A suite historica passou 231 testes. Comparacao da suite atual em
Python 3.12 com dependencias fixadas: base exata `26b4366` executou 3782 testes;
candidata antes do ultimo ajuste de guarda do transporte executou 3832. Ambas
tiveram os mesmos 10 failures e 27 errors, nos mesmos 37 casos e com as mesmas
causas; nenhuma regressao nova nesse recorte. O ultimo ajuste preserva resposta
de rotacao ate o wrapper bloquea-la, e seus testes focados foram reexecutados.
Isso nao e suite geral verde, CI Python 3.11 nem teste real de renovacao Google.
As diferencas da base `26b4366` para LIVE sao executores administrativos,
respectivos testes e documentacao; nenhum deles entra neste release.

Falhas gerais preexistentes incluem simulacao de SQL PostgreSQL em SQLite,
fixtures de cancelamento/clinica/recipient handoff e assercoes de supervisor.
Nao foram alteradas para mascarar o resultado. Revisao feita por agentes
separados da mesma sessao, nao por um auditor humano externo.

Base de publicacao: commit LIVE de READ `1ead430c48ad42d155bc3d1e9cb04b88441e7af3`.
Incluir somente os cinco modulos de runtime alterados, dois arquivos de testes e
este documento; nao incluir executores administrativos da PR #219 no release.
Nao habilitar auto-deploy nem publicar a branch antiga configurada no Render.

Antes da publicacao, registrar SHA exato, revisao independente do delta e
resultados locais da suite geral/focada. Publicar somente no WEB LAB existente
apos autorizacao para a nova versao. Manter banco/rede/plano/instancias e flags
de WRITE/piloto como estao. Conferir cota de build antes de usar minutos pagos;
nao contratar recurso ou excedente pago para esta tarefa.

Ativar a flag somente na versao revisada, verificar LIVE no SHA exato e testar a
interface normal. Um teste com token ainda valido comprova READ, mas nao prova
renovacao real; conferir a renovacao em consulta posterior ao vencimento, sem
forcar expiracao por UPDATE. Registrar somente status/horarios sanitizados.
Nao iniciar supervisor ou enviar mensagem a paciente para validar este READ.

Rollback: desabilitar a flag e/ou republicar o SHA anterior autorizado. A fonte
persistida nao foi modificada pela nova implementacao. Depois do vencimento do
access token salvo, a versao anterior volta a precisar de manutencao privada.

Referencia do protocolo: https://developers.google.com/identity/protocols/oauth2/web-server#offline

## Correcao de afinidade de dependencias — 13/11/2026

O host conserva StorageDependencies (vault e clock identicos) quando reconstrói
o backend por vencimento dos certificados Google. O leitor recebe um resolver
com certificados atuais e compartilha o mesmo refresher, cache e holds. A
factory recusa qualquer troca de identidade do vault ou clock, inclusive em um
objeto OAuth ja usado, antes de construir outro leitor ou chamar o provedor.
Uma alteracao de configuracao continua exigindo reinicio controlado; nao se
descarta um hold para aceitar dependencias novas.

Validacao focal: 119 testes offline PASS em Python 3.12, incluindo 7 regressoes
novas de afinidade, composicao real sem I/O, atualizacao de certificados,
reconstrucao falha e preservacao de resultado incerto. Banco e Google simulados;
criptografia real. Nao e suite geral, revisao independente ou READ real. A
comparacao com a base imutavel 12e942ca reproduz as falhas dos novos testes.

Esta correcao nao provisiona as duas tabelas ausentes, nao altera consentimento
ou prazo da policy e nao comprova aceitacao do refresh token pelo Google. O
teste conectado ainda precisa dessas precondicoes e da versao revisada no
servico gratuito de teste; nenhuma ativacao e feita por este documento.
