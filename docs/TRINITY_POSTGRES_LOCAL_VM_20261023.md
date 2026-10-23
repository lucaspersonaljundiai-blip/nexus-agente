# PostgreSQL real local para validação da Trinity

Em 23/10/2026, das **12h46m20s às 12h46m37s de Brasília**, foram executados os
26 testes do PR #65 com PostgreSQL 16.15 nativo em uma VM Linux descartável.
Resultado: **26 aprovados, 0 falhas, 0 erros, 0 pulados**.

Os nove arquivos originais de código, migração e testes correspondem byte a byte
aos blobs do commit `ed1396edf5c4d421d163b4da83f135f1fffdc305`.
Esta proposta acrescenta infraestrutura local e evidências; não altera aqueles
arquivos, o fluxo do aplicativo ou os workflows existentes.

## Capacidade acrescentada

O ambiente Work não disponibilizou Docker/Podman nem PostgreSQL pré-instalado.
Seu mapeamento de usuário local também impediu a troca para um usuário de serviço.
A alternativa foi uma VM QEMU em emulação TCG, sem KVM e sem privilégios de host:
o PostgreSQL roda como usuário não root dentro do sistema convidado.

O builder prepara initramfs com os pacotes extraídos, bibliotecas necessárias,
PostgreSQL e uma conta de serviço do convidado. O runner inicia a VM, espera o
marcador de bootstrap, verifica o banco e a conta SQL, aplica somente a migração
de teste e executa a suíte. Recusa fontes diferentes dos nove blobs fixados,
testes pulados ou contagem diferente de 26. Encerra a VM mesmo em caso de erro.

O cliente SQL usa `nexus_runner`, sem SUPERUSER, CREATEDB, CREATEROLE ou REPLICATION.
A porta do host é vinculada exclusivamente a `127.0.0.1`; o backend de rede da VM
usa `restrict=on`. Não há credenciais da Render nem acesso a serviços externos.
A execução final terminou com zero registros sintéticos remanescentes e a porta
local fechada após o encerramento da VM.

## O que foi comprovado

- Os 24 testes unitários, contratuais e de seleção segura do alvo passam.
- Quatro conexões concorrentes disputam uma vaga e somente uma vence.
- Uma gravação confirmada fica visível por uma nova conexão, e a vaga ocupada
  não pode ser reclamada por outro agendamento.

O banco usa armazenamento em RAM da VM. Embora fsync e synchronous_commit estejam
habilitados, **não foi testada durabilidade após queda de energia, crash/restart
ou perda do host**. Essa execução também não comprova conexão com a Render,
Google OAuth/Calendar real, Meta/WhatsApp, operação ponta a ponta, nem os novos
adaptadores de outros agentes. Não houve dispatch de Actions, gasto novo,
alteração de infraestrutura ou deploy.

## Repetir em ambiente compatível

Requer Linux x86_64, Python 3.12, psycopg 3.3.6, `apt-get`, `dpkg-deb` e `ldd`.
Os pacotes Ubuntu 24.04 usados constam no manifesto de evidência, com SHA-256.
O builder usa também bibliotecas compartilhadas e zoneinfo do host; o hash do
initramfs produzido está no resultado, e uma reconstrução pode ter hash diferente.

Baixe os pacotes sem instalar serviços no host e extraia-os para um diretório
local. Os índices apt precisam estar disponíveis para esse procedimento.

```sh
mkdir -p /tmp/nexus-pg-lab/packages /tmp/nexus-pg-lab/root
cd /tmp/nexus-pg-lab/packages
apt-get -o APT::Sandbox::User=root download \
  busybox-static postgresql-16 postgresql-client-16 libpq5 \
  qemu-system-x86 qemu-system-common qemu-system-data seabios \
  libfdt1 libpmem1 libndctl6 libdaxctl1 librdmacm1t64 libibverbs1 \
  libslirp0 liburing2 libaio1t64 libnl-route-3-200 \
  linux-image-6.8.0-138-generic
for package in ./*.deb; do
  dpkg-deb -x "$package" /tmp/nexus-pg-lab/root
done
```

Da raiz deste checkout, com os arquivos da base fixada presentes:

```sh
python tools/build_trinity_pg_vm.py \
  --package-root /tmp/nexus-pg-lab/root --output /tmp/nexus-pg-lab/image
python tools/run_trinity_pg_vm.py \
  --package-root /tmp/nexus-pg-lab/root --vm-dir /tmp/nexus-pg-lab/image \
  --output /tmp/nexus-pg-lab/results
```

Use diretórios de saída novos a cada repetição. Falta de pacote/biblioteca,
virtualização/emulação indisponível, porta ocupada, divergência de fonte ou erro
de bootstrap deve produzir falha, nunca alegação de PostgreSQL validado.

## Evidências

- `docs/evidence/trinity-pg-vm-20261023.json`: resultado e identidade do servidor.
- `docs/evidence/trinity-pg-vm-20261023-tests.log`: resultado individual dos testes.
- `docs/evidence/trinity-pg-vm-20261023-packages.json`: versões e hashes dos pacotes.

Próxima etapa: revisar estes scripts e aproveitar a execução local para validar
outros componentes isolados. A conectividade com a Render e a composição real do
aplicativo continuam sendo etapas independentes.
