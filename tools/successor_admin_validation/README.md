# Sucessor administrativo — preparação local

**Não autorizado para operação.** Nenhuma execução PostgreSQL, Google, Render, publicação ou CI ocorreu nesta preparação.

Base: runtime `62b86a8`, digest `f712fd84…`. O runtime não foi modificado. O módulo não tem CLI, ação padrão ou geração automática de run, nonce ou autorização.

## Implementação
`rollover.py` reutiliza as verificações finitas existentes e acrescenta:
- execução somente após a autoridade anterior expirar; run, nonce e referência de aprovação distintos;
- janela clínica de 2h, políticas até A e fence até T1;
- preimagens exatas, identidade/owner/TLS/PG/source pins, locks NOWAIT e timeouts;
- snapshot privado integral antes/depois planejado do fence, com hash, persistência externa e readback obrigatório antes do CAS;
- atualização do estado operacional do fence por CAS e **geração +1**, sem reset;
- preservação de todas as approvals, claims e linhas anteriores de `window_history`; nova janela pela função existente;
- sete `ALTER POLICY` que trocam somente o literal do run; clínica, grupo, role e demais predicados permanecem iguais;
- configuração atual exata ou sucessora explícita, inclusive 2→3;
- quatro aceites, ausência de bookings, leases e locks, journals reconciliados;
- marcador O_EXCL, resultado de COMMIT desconhecido sem retry e barreira de relógio final após ALTER/readback.

Não há criação de schema, usuário, grant, credencial ou escopo Google. Não há UPDATE/DELETE de approvals ou auditoria.

## Retenção externa do fence
A linha fence representa estado operacional mutável, não um log histórico. Sua versão anterior será preservada em arquivo privado auditável, não em uma nova tabela.

`archive_bundle(packet)` contém todos os 13 campos antes/depois planejado, hash do packet, hashes de approvals/history/policies e preimagem da configuração. O operador deve realmente persistir o arquivo **fora do worker**, relê-lo e comparar o hash. O recibo vincula essa evidência, mas um booleano não prova a honestidade do armazenamento.

Antes do COMMIT, o pós-estado real é comparado ao pós-estado já arquivado. Após COMMIT, guardar também seu recibo e readback independente. Se o usuário exigir WORM ou uma política formal de retenção, isso será um gate separado. Não alegar imutabilidade do fence no banco.

## Validação realizada
- `python -B -m unittest test_rollover -q`: **15 PASS**, somente offline.
- Regressão usa o decoder real do runtime62; a árvore materializada tem **200/200 hashes correspondentes** ao source-map.
- Revisão independente do helper favorável para preparação local, sem GO operacional.

Os testes cobrem datas, run/nonce/claim reutilizado, estado desconhecido, preimagem adulterada, sete policies, CAS concorrente, configuração 2→3, marcador de execução única, commit incerto e rollback.

## Fixtures PG preparadas, não executadas
- `test_rollover_pg.py`: cinco casos reais do núcleo CAS/RLS, rollback e proteção write-once de claim.
- `test_successor_stage_pg.py`: três casos do **stage completo**: AEAD/configuração 2→3 e preservação; deadline real após sete ALTER/readback; falha SQL tardia e rollback.

O harness completo reutiliza o bootstrap descartável existente e suas identidades sintéticas. Não simula os resultados de SQL, custódia ou decifragem de policies/config/scope. A substituição de alvo cobre apenas banco/TLS locais e owner de fixture. Os 18 pins RLS são deparse da mesma estrutura, com grupo/run sintéticos, não pins da produção. O recibo de arquivo externo é explicitamente fictício no teste.

O bootstrap descartável usa DDL, commits e resets, exclusivamente após marcador e DSN fixo `127.0.0.1:55449/nexus_test`, usuário `agent`. As conexões subsequentes só podem usar as roles sintéticas permitidas. Nunca apontar para Render.

Modo portátil: `NEXUS_SUCCESSOR_SOURCE_ROOT` aponta para um checkout62 completo, cujas fontes/SQL/manifests são conferidas antes do bootstrap; nesse modo não há fallback a `/workspace/shared`. Nenhum teste inicia servidor, dispara CI ou chama provider por conta própria.

**Limites:** PG ainda não executado. Esses testes não provam OIDC, Google, retenção externa real ou E2E do piloto. O harness completo executa stage e rollback; o tratamento de COMMIT de `apply_once` permanece coberto pelos testes offline de resultado incerto.

## Próximo caminho, condicionado à autorização
1. Validar o harness em PG descartável sem cobrança adicional; não tratar a preparação como PASS de PG.
2. Obter autorização específica da rodada distinta e da retenção externa. Não reutilizar a aprovação antiga.
3. Escolher identificadores e horários somente após prontidão. Se os quatro horários atuais não servirem, aprovar nova configuração; o helper não aprova a própria configuração.
4. Capturar preimagens em leitura, após o encerramento de A, sem outro executor. Preparar o manifesto esperado dos 18 pins RLS pela função pura `policy_postimage_manifest` e revisá-lo. Não reutilizar o pinfile antigo depois da troca.
5. Persistir/reler o arquivo externo; aplicar uma vez, conferir COMMIT/readback, e só depois executar o custodian explicitamente autorizado para o **novo** run.
6. Exigir identidade, aceites, configuração, fence T1, políticas A e readiness fresca antes dos gates e START. Nunca reutilizar o claim anterior.

Não renovar o aprovador enquanto sua validade existente cobrir a operação. A sessão legítima de 8100s deve ser recente. Usar Google existente apenas em NEXUS — Testes; nenhum novo convite é necessário.

## Pedido operacional futuro
> Posso executar uma nova rodada, mantendo a tentativa anterior e seus registros intactos? Vou atualizar somente o estado operacional e as restrições da rodada para uma nova janela, preservando a versão anterior em arquivo privado verificável. Usarei o mesmo banco, os quatro participantes que já aceitaram e a conexão existente somente na agenda NEXUS — Testes, para consultas fictícias. A janela de testes será de 2h, com serviço ligado por até 2h30 e no máximo US$ 0,05 adicionais, desligado ao concluir ou falhar. Se necessário, atualizarei apenas os quatro horários de teste. Não criarei usuários, acessos Google ou permissões mais amplas.

O pedido só deve ser usado após validação e identificação do delta/horários. O limite de custo é controlado operacionalmente, não uma trava automática do Render. A instrumentação opcional do runtime não integra este pacote mínimo.
