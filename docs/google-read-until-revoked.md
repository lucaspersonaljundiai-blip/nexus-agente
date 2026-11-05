# Google READ valido ate revogacao

Lucas solicitou substituir renovacoes de duas horas por autorizacao continua
de leitura, pausavel e revogavel. O diagnostico privado do LAB encontrou o
binding esperado e os flags de consentimento/autorizacao ativos, mas a politica
estava vencida. Isso comprova uma condicao impeditiva, nao todas as condicoes
necessarias para uma leitura operacional.

## Implementacao

O schema existente aceita `valid_until = 'infinity'::timestamptz`, o valor
especial positivo do PostgreSQL que representa ausencia de vencimento.
Referencia: https://www.postgresql.org/docs/current/datatype-datetime.html#DATATYPE-DATETIME-SPECIAL-VALUES

O repositorio projeta exclusivamente esse valor para o deadline autenticado
da sessao/delegacao antes de enviar o resultado ao driver Python. Assim nao
e preciso converter infinity para datetime, mudar o schema, nem criar um
flag adicional. Uma politica finita continua com a mesma data e comportamento.

Esta consulta SELECT nao torna nenhuma politica continua. O administrador
precisa provisionar explicitamente infinity para a linha correta, com
autorizacao da clinica e pelo canal administrativo auditado. Consentimento
antigo registrado no banco nao autoriza por si so ampliar sua duracao.

O prazo da sessao/delegacao, o vinculo da clinica/agenda/conta, a validacao do
envelope, as permissoes, a revisao e as verificacoes de pausa/revogacao continuam
obrigatorios. A sessao nao se renova por causa desta politica. Credenciais
Google continuam sujeitas a expiracao e revogacao independentes. READ continuo
nao concede WRITE e nao inicia o supervisor.

## Ativacao administrativa pendente

1. Revisar e implantar o codigo aprovado antes de gravar infinity: o codigo
   antigo pode falhar ao decodificar esse valor no driver.
2. Confirmar autorizacao explicita continua e registro auditavel para o binding
   exato. Validar envelope, revisao, flags e privilegios em canal privado.
3. Preparar e revisar executor administrativo que altere exclusivamente
   `valid_until` para infinity, por compare-and-swap da revisao/preimagem da
   unica linha. Preservar flags/envelope; o trigger deve avancar revision.
   Nao conferir UPDATE ao runtime, nao repetir um COMMIT incerto e nao abrir rede.
4. Confirmar via leitura privada que a linha tem infinity e os flags esperados.
   Solicitar uma verificacao controlada pelo NEXUS. Somente
   `read_confirmed=true` comprova leitura operacional; nenhum teste local basta.

Para pausar/revogar, manter o caminho administrativo existente de alteracao dos
flags com incremento da revisao. O reader revalida em cada pagina e descarta
mudancas detectadas. A revogacao nao e uma garantia de cancelamento instantaneo
de uma requisicao ja em voo no provedor.

## Validacao

`python -m unittest discover -s nexus_integrado/tests -p test_google_read_until_revoked.py -v`

A suite usa AES-GCM real com chaves ficticias e conexao/repositorio simulados.
Cobre sessao/delegacao, politica finita, expirada, flags de negacao, revogacao
com nova revisao, envelope adulterado e binding estrangeiro. A projecao CASE e
simulada; isso nao e ensaio PostgreSQL, CI remoto nem Google E2E.
Antes de implantar, validar o SELECT parametrizado contra PostgreSQL isolado,
inclusive infinity e -infinity, com o driver usado no LAB. Valores fora do
intervalo do driver devem continuar falhando de forma sanitizada.

Nenhuma escrita de banco, migracao, merge, deploy, START ou OAuth foi realizada
durante a preparacao desta alteracao.
