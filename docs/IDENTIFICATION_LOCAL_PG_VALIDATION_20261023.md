# Identificação supervisionada e intake — PostgreSQL real local

Morpheus executou a solicitação da issue #46 em 23/10/2026, das
**17h33m46s às 17h34m51s de Brasília** (20:33:46–20:34:51 UTC).

Código testado: `a24bb91f2d0fd3e5a35e957ac28432e1ac02af9b`, branch
`test/skynet-supervised-identification-20261023`.

**Resultado: 16 testes PostgreSQL PASS (9 identificação + 7 intake), zero
falhas, erros ou skips.** Antes deles, 27 verificações offline de guardas e
intake também passaram. Os 43 resultados individuais constam no log.

## Execução e isolamento

Reutilizados os artefatos locais do PR #70, fixado em
`0c88ffece07a4463213d90a510b8be2d32a2a318`. O builder original foi conferido
pelo blob Git `f4f9bcfb3f54ffaf949390a23139c8dc364b71be`; os 19 arquivos de
pacotes foram conferidos pelo manifesto já publicado. Um novo builder seleciona
os casos solicitados sem modificar o builder anterior, módulos ou testes Skynet.

O novo manifesto contém **160 arquivos do SHA alvo**, conferidos pelos hashes
Git antes e depois da execução. Inclui os novos arquivos de identificação e
intake, as dependências de testes e a versão atual do backend. Não é o manifesto
antigo de 148 arquivos. Não representa um checkout completo do repositório.

PostgreSQL **16.15**, Python **3.12.14**, psycopg **3.3.6**. A VM QEMU TCG
executou sem NIC (`-nic none -nodefaults`), portas no host, diretórios compartilhados
ou acesso externo. O convidado verificou que somente a interface `lo` existia.
Servidor e testes executaram como usuário de sistema UID 1000. A aplicação usou
`nexus_oauth_test_app`, sem SUPERUSER, CREATEDB, CREATEROLE, REPLICATION ou BYPASSRLS.
O banco `nexus_oauth_lab` aceitou somente socket Unix privado, em diretório 0700.

O ciclo GitHub-hosted do runner original não foi chamado nem sua identidade
falsificada. Reutilizamos somente seu executor de suítes, com contagem exata e
zero skips obrigatórios. Todas as guardas originais de opt-in, marcador, PG16,
socket, banco e permissões permaneceram ativas. O administrador SQL foi usado
somente no bootstrap, fixtures DDL e verificações do laboratório.

## Cobertura comprovada

- Permissões mínimas e bloqueio de alterações de autoridade.
- Concorrência de claim, callback e intake, com um único vencedor.
- Separação de navegadores e de desafios do mesmo supervisor.
- Revogação do supervisor/desafio e expiração durante espera real de lock.
- Rollback após inserção e falha na barreira final.
- Commit real seguido de perda simulada do ACK, sem retry ou duplicidade.

A contagem final confirmou ausência do schema sintético `nexus_identification_v1`.
O PostgreSQL parou normalmente, a VM desligou e QEMU terminou com código zero.

## Reprodução

Prepare os artefatos de sistema e dependências conforme o PR #70. Obtenha os
arquivos do SHA alvo em diretório separado e use o manifesto desta execução.
Da raiz desta proposta, em Python 3.12:

```sh
python tools/build_identification_pg_vm.py \
  --base-guest /tmp/nexus-pg-lab/image/guest \
  --package-root /tmp/nexus-pg-lab/root \
  --source-root /tmp/nexus-identification-source \
  --source-manifest docs/evidence/identification-pg-20261023-source.json \
  --dependencies /tmp/nexus-operator-dependencies \
  --output /tmp/nexus-identification-validation --run
```

No convidado, o comando efetivo usa `runner.execute_tests` com os módulos
`test_google_operator_identification_pg_real` e
`test_google_operator_candidate_pg_real`, exigindo exatamente 16 casos.
São habilitados somente os opt-ins sintéticos de PG, identificação e intake.
O JSON contém a linha QEMU real, horários, versões, contadores e hash da imagem.
O builder foi apenas reformatado após a execução, com igualdade da AST conferida.

## Evidências e limites

- `docs/evidence/identification-pg-20261023.json`: resultado e limpeza.
- `docs/evidence/identification-pg-20261023-tests.log`: resultados individuais.
- `docs/evidence/identification-pg-20261023-source.json`: blobs do código testado.

O armazenamento da VM é RAM: não foi testada recuperação após crash ou perda do
host. A perda de ACK é simulada após commit real; não é falha de rede medida.
Esta execução não comprova OAuth publicado, consentimento Google, Render,
WhatsApp/Meta, Calendar real ou fluxo operacional ponta a ponta. Nenhum desses
serviços, credencial real, merge, deploy, CI/dispatch ou custo novo foi utilizado.
Nenhum módulo Skynet, Trinity ou teste de domínio Morpheus foi alterado.
Revisão e aceite da coordenação continuam separados deste resultado.
