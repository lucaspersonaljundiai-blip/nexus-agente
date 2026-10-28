# Compatibilidade offline das ofertas — 28/10/2026

Base Skynet: `496dfc8a0e61f6513ed1a3bae83b95c232aec41a`, branch `feat/skynet-piloto-google-whatsapp-20261028`.
Referências: PR #86 (laboratório Morpheus), #46 (piloto), #171 (leitura do banco já concluída).

## Resultado e mudança

O handler Meta desta base já passa `offer_ttl_seconds=300`. Não é necessário copiar o motor SQLite da PR #86 para esse runtime PostgreSQL. O caminho Calendar separado recebe o prazo pelo bootstrap administrativo; este ensaio não afirma que a configuração implantada seja de 300 segundos.

Foi acrescentado somente um verificador Morpheus e quatro testes de fronteira em `tools/morpheus_lab`, com evidências. Nenhum módulo ou teste existente da Skynet, sender, recibos, configuração ou workflow foi alterado.

A execução direta dos 52 contratos legados terminou com 2 falhas de subtestes e 9 erros (`baseline.log`). Os doubles substituíam `sys.modules['psycopg']`, mas o runtime passou a importar e chamar `google_service_scram_pg.connect_service`; os doubles não representam esse novo ponto de conexão. A primeira falha de import não demonstra defeito no PostgreSQL hospedado.

O verificador faz uma adaptação exclusivamente no processo de testes: encaminha a fábrica de conexão ao double explícito de cada teste e rejeita o driver real nessa etapa. Em seguida restaura a fábrica e testa seu contrato de autenticação separadamente. Essa adaptação não corrige nem torna verde automaticamente o comando antigo de CI; os testes originais permanecem intactos.

| Grupo executado | Testes | Resultado |
|---|---:|---|
| WSGI/HMAC, snapshot, vencimento após INSERT, journal Calendar e sender/recibos, com adaptação de fixtures | 52 | PASS |
| Fronteiras exatas de 300 segundos no motor atual | 4 | PASS |
| Fábrica SCRAM e conexão dos consumidores, sem adaptação da fábrica | 14 | PASS |

Total desta execução: **70 testes locais, zero falhas/erros/skips**. Não somar aos 186 testes históricos da PR #86. Os quatro casos novos verificam confirmação aos 299 segundos e replay único; rejeição aos 300 após restauração de sessão serializada; seleção vencida; rollback de uma inserção cuja espera atravessa o prazo. A restauração de uma linha em um novo cursor simulado não é teste de reinício real do processo ou do banco.

## Reprodução

Usar a árvore desta entrega, com as dependências do repositório já disponíveis, e executar da raiz:

```bash
PYTHONDONTWRITEBYTECODE=1 python tools/morpheus_lab/verify_runtime_offer_300.py
```

Ambiente executado: Python 3.12.14, psycopg 3.3.6 e libpq 18.6 reutilizados do ambiente local. O runner verifica os hashes Git dos 378 arquivos-base materializados antes de importar o código. `source_manifest.json` permite reproduzir essa conferência em um checkout completo. O teste não executa todos os arquivos do manifesto nem representa a suíte integral.

`result.json` é o resultado da execução final; `validation.log` contém os nomes dos testes. Sockets e conexões reais do driver ficam bloqueados, ambiente de configuração vazio, fixtures sintéticas, zero I/O de provedores. O baseline foi executado com dependência disponível; a tentativa preliminar sem driver não é contada como resultado do produto.

## Limites e próxima dependência

Não houve merge, deploy, alteração de dados/configuração/credenciais, mensagem real, gasto ou CI remota. PostgreSQL, autenticação SCRAM negociada em rede, Meta e Google reais **não foram validados**. O GET/POST do WSGI é chamado localmente; os contratos de ingestão e Calendar usam doubles, não uma única jornada externa.

A leitura manual de privilégios/estrutura já foi encerrada na #171: não pedir nova coleta. Resta executar M0 no host de integração autorizado, com bootstrap, concessões e agenda de testes válidos e evidência correlacionada de uma mesma execução. Esta rodada não consultou o serviço Render nem confirma seu SHA atual. Não cria novo gate antes do piloto nem altera a matriz E2E.
