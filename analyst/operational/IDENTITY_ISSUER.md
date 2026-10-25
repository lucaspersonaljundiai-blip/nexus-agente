# Emissor externo de identidade — Morpheus

Responsável proposto: Morpheus, em um processo temporário no executor da sessão,
fora do serviço Render. Esta entrega prepara o componente; NÃO ativa uma chave,
credencial GitHub, endpoint, transporte ou implantação.

## Custódia e escopo

`IdentityReadIssuer` cria uma chave Ed25519 somente com `enabled=True` e política
pública válida. A importação e o padrão desativado não criam chave. A chave privada
fica no objeto em memória do processo externo. Não existe função de importação,
exportação ou persistência da chave, leitura de env/arquivo, rede, CLI ou log.
Somente `public_policy()` sai para a configuração do Render; ela contém a chave
PÚBLICA, audience, login/ID e `capability_kind=github_user`.

A emissão aceita somente a operação `github_identity_read`, fixando audience e
conta na criação. Emite um envelope canônico compatível com PR143, TTL de 1–60s.
O objeto aceita UMA tentativa de emissão; erro também o consome. Lock serializa
emissão e fechamento. `close()` descarta a referência, inclusive pelo contexto
`with`; a emissão descarta sua referência mesmo em erro. Serialização via pickle
é recusada. A sessão só permite emitir até 600s após criação, por relógio monotônico.

Isso não é um cofre, KMS, HSM nem isolamento entre processos privilegiados. Python
não garante zerar a memória; crash dumps, swap, snapshots e inspeção do host não
são controlados pelo helper. A expiração é checada ao emitir, não por apagador em
background. O operador precisa encerrar o processo ao concluir, falhar ou exceder
o prazo. Não armazenar objetos/envelopes em logs, histórico, chat, issues ou Library.
Não usar o vetor público de teste como chave operacional.

## Procedimento para UMA operação autorizada

1. Antes de criar chave, confirmar autorização, ambiente externo, alcance HTTPS
   ao diagnóstico existente, fonte segura da credencial GitHub e configuração
   preparada. O executor desta sessão apresentou TIMEOUT ao consultar o `/health`
   público em 25/10/2026. Isso não identifica a causa, não prova falha do Render
   e NÃO comprova um emissor remoto operacional. Não contornar restrições de rede.
2. Após a autorização específica, iniciar o processo temporário e criar um objeto
   habilitado. Publicar somente a política pública no destino autorizado; a chave
   privada nunca vai para o Render. Salvar Secret Files é parte da implantação.
3. O MESMO processo deve permanecer vivo durante a configuração/deploy. Validar
   LIVE/SHA e aquecer `/health` antes de chamar `issue()`. Se o processo cair ou
   passar de 600s, não recuperar a chave nem reusar política antiga: invalidar a
   tentativa e replanejar a substituição da chave pública com o operador.
4. Chamar `issue(authorization_id=<id único>, ttl_seconds=60)` no processo externo.
   Enviar os bytes diretamente pelo transporte HTTPS autorizado ao endpoint fixo
   `/admin/github-identity-read`; não imprimir o envelope. O helper NÃO fornece
   transporte: seu chamador ainda precisa de acesso comprovado, TLS válido,
   destino fixo, redirects/retries bloqueados e resposta limitada/sanitizada.
5. Encerrar/fechar mesmo em timeout; não repetir automaticamente. Registrar apenas
   autorização identificada sem assinatura, serviço/SHA/horário e resultado
   sanitizado. `verified`/200/`account_matches=true` prova só a identidade GitHub.

Conta sugerida pela Skynet: `lucaspersonaljundiai-blip`. Confirmar o ID e que a
credencial provisionada é dessa conta; autor de comentário/clone não comprova
isso. Credencial de usuário e chave privada Ed25519 são segredos diferentes; a
primeira pertence ao Render, a segunda exclusivamente ao emissor externo.

## Evidência desta entrega

Seis testes novos focais usam exclusivamente o vetor PÚBLICO RFC8032 já usado no
projeto; geração aleatória operacional é substituída pelo vetor nos testes.
Uma assinatura é verificada pela IdentityAdmin REAL do SHA base da PR143;
somente a resposta GitHub é simulada. Também cobrem adulteração, emissão concorrente,
TTL/política inválidos, expiração, encerramento, ausência de saída/arquivos,
serialização recusada e erro sanitizado. Nenhuma suíte anterior é repetida.

```text
python -B -m unittest analyst.operational.test_identity_issuer -v
```

Base: PR143 `1fc75690db46f45222c12462e08d0fe50d5b72f4`.
Documentação da biblioteca consultada: https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/
O teste local usa Python 3.12.14 e cryptography 50.0.2; isso não certifica o host
remoto nem a proteção de memória desse host. A revisão final de código e custódia
permanece com Engenheiro/Guardião; sem aprovação de deploy implícita.
