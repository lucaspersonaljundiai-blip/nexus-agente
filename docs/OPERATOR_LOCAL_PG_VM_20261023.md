# Validação local do login do operador — PR #66

Execução em **23/10/2026, 15h38m03s–15h39m20s, Brasília**.
Código alvo: `846b824b4c21ab909b8491c7ef562c3a10893fa6`.

Resultado: **329 testes offline + 12 testes PostgreSQL reais aprovados**, sem
falhas, erros ou testes pulados. A execução cobre a versão atual do PR #66,
posterior ao commit `23a8f27` que havia sido validado em CI. Não houve nova CI.

## Escopo e fronteiras

Esta é uma reexecução separada da execução da Skynet, com contexto conhecido,
não uma revisão cega ou aprovação final de segurança. Foram preservados os
arquivos e as proteções dos testes originais. O manifesto lista **148 blobs Git
verificados byte a byte** antes de preparar o convidado.

O PostgreSQL 16.15 e o Python 3.12 executaram dentro de uma VM QEMU TCG local.
A conta de sistema do servidor e dos testes era realmente não root no convidado.
O PostgreSQL aceitou somente socket Unix privado, sem listener TCP.
A VM foi iniciada **sem placa de rede**, compartilhamento de diretórios ou porta
publicada no host; os testes HTTP offline usaram somente loopback do convidado.

O runner original `run_operator_login_pg_lab.py` exige GitHub-hosted Linux para seu
ciclo de vida. Não falsificamos essa identidade nem executamos esse ciclo fora
do ambiente admitido. O novo ciclo de vida local usa a seleção e o executor de
suítes desse arquivo, mantendo seu código original. As classes reais exercitam
as guardas originais, o marcador dedicado, o banco `nexus_oauth_lab`, o socket
Unix e o papel restrito `nexus_oauth_test_app` sem SUPERUSER, CREATEDB, CREATEROLE,
REPLICATION ou BYPASSRLS. A conta administrativa é usada só nas fixtures DDL,
como definido pela suíte.

O novo builder reutiliza o convidado preparado pela capacidade do PR #68, sem
alterar aquele builder ou runner. Acrescenta ao convidado o Python, as dependências
isoladas e os arquivos fixados do PR #66. Os arquivos Skynet/Morpheus não são
alterados nesta proposta; os workflows são lidos como dados, nunca disparados.

## O que os testes exercitaram

- Runtime desabilitado e smoke HTTP de loopback, composição, login e sessão.
- Claim concorrente, isolamento por navegador e bootstrap concorrente/único.
- Rotação/revogação de sessão e rollback após colisão.
- Espera de lock realmente observada ultrapassando deadline e barreira temporal
  final após escritas, com rollback.
- Desafios de navegador, cifragem, adulteração, TTL e consumo de intent expirado.

O executor original exige exatamente 329/12 casos e zero skips. Os logs e os dois
contadores foram conferidos antes de registrar o resultado. Ao final o servidor
foi parado e a VM desligada; o processo QEMU terminou com código zero.

## Repetir

Primeiro prepare os pacotes e o convidado base conforme
`docs/TRINITY_POSTGRES_LOCAL_VM_20261023.md`. Use Python 3.12 e diretórios novos.
Obtenha o checkout do commit alvo em um diretório separado; não substitua a branch
em uso por outro agente.

Instale as dependências em diretório próprio, usando os manifests desse checkout
e `psycopg[binary]==3.3.6`. O resultado JSON registra as versões efetivamente usadas.
O builder copia bibliotecas Python do host e dependências para o convidado, sem
instalar ou iniciar PostgreSQL no host; o módulo GUI Tkinter não é necessário e
não é incluído.

Da raiz desta proposta:

```sh
python tools/build_operator_pg_vm.py \
  --base-guest /tmp/nexus-pg-lab/image/guest \
  --package-root /tmp/nexus-pg-lab/root \
  --source-root /tmp/nexus-operator-source \
  --source-manifest docs/evidence/operator-pg-vm-20261023-source.json \
  --dependencies /tmp/nexus-operator-dependencies \
  --output /tmp/nexus-operator-validation --run
```

O diretório de saída deve ser novo. O processo é limitado a cinco minutos e é
encerrado em caso de timeout. Resultado e console ficam no diretório de saída.
Não substitua guardas ou testes para fazer uma execução falha parecer aprovada.

## Evidências e limites

- `docs/evidence/operator-pg-vm-20261023.json`: resultado, horários, versões,
  hash de imagem e contadores.
- `docs/evidence/operator-pg-vm-20261023-tests.log`: resultados dos 341 casos.
- `docs/evidence/operator-pg-vm-20261023-source.json`: proveniência dos arquivos.

O armazenamento do convidado é RAM. Isto **não comprova durabilidade após
perda do host/energia**, Gunicorn/Render, Google real, consentimento, callback
publicado, WhatsApp, Calendar ou fluxo ponta a ponta. Não incorpora a correção
Calendar/Morpheus `19dde2d` nem conecta o candidato Calendar #64.
Os testes PostgreSQL usam dados sintéticos, e os provedores permanecem simulados.
Nenhuma credencial real, banco Render, envio, migração publicada, deploy, merge,
dispatch, rotina agendada ou custo de infraestrutura foi utilizado/alterado.

O diagnóstico Render observado separadamente às 15h23 ainda reportava Google
desabilitado e configurações de cliente/vínculos não reconhecidas. Validar o
código local não corrige essa configuração nem substitui o consentimento humano.
