# Validação independente do PostgreSQL real

Executa os 11 testes cliente/servidor originais do pacote OAuth da Skynet,
versão 2, e os 103 controles offline. A implementação é uma cópia imutável
em `package/`; nenhum módulo do runtime publicado é substituído.

Origem: NEXUS_PATCH_GOOGLE_OAUTH_HTTP_2026-10-23.zip, SHA256
`a4943e28ab1f1d1644bfc658f112feb5924f8f21e0a448aa8ce02854937e75f4`.
Dependências recuperadas do PR #26 em
`1dbc49ccfd0e722a2fdeeeee80e17d8116fd45dc`, com os blobs conferidos.
`manifest.json` fixa os hashes de todos os arquivos usados.

O executor usa PostgreSQL 16, psycopg 3.3.6 e cryptography 50.0.2.
Cria um cluster descartável como usuário não-root, socket Unix privado,
TCP desabilitado, role sem privilégios administrativos e durabilidade ativa.
Confere a identidade do cluster antes de permitir os resets de schema da fixture.
Os testes exercitam quatro disputas de oito processos, sessão/PKCE, rollback,
commit com resposta perdida, criptografia, replay e persistência após restart.
Zero skips e exatamente 11 testes são exigidos. O cluster é encerrado no final.

O workflow só é automático nesta branch de teste. Permissão de repositório:
somente leitura; nenhum secret do projeto é referenciado. Logs e resultado JSON
são artefatos de CI. A execução não aceita DSN remoto e não altera o Render.
Google, identidade e consentimento continuam simulados. Não valida WhatsApp,
OAuth real, Calendar real, nem a integração destes módulos no runtime publicado.

Reprodução em executor Linux não-root com PG16 em /usr/lib/postgresql/16/bin:

```sh
python -m venv /tmp/nexus-pg-review-venv
/tmp/nexus-pg-review-venv/bin/pip install -r qa/oauth-pg-review/package/requirements-google-oauth-pg-test.txt
NEXUS_PG_REAL_TESTS=local-synthetic-only /tmp/nexus-pg-review-venv/bin/python qa/oauth-pg-review/run_ci.py
```

O status PASSOU só deve ser registrado após consultar a execução terminal e
o artefato `result.json`. A criação do workflow por si só não prova os testes.
