# Assistente NEXUS — Segurança do transporte Google e webhooks Meta (pré-piloto)

Data: 21/10/2026. Branch de desenvolvimento consolidada `release/nexus-offline-pilot-candidate-20261021`. Nenhuma mudança na branch principal, no sandbox hospedado, nas contas reais do Google ou Meta, ou no projeto NÁUTILOS.

## Incidente potencial 1 — Desvio de credencial em redirecionamento Google

O leitor existente `google_readonly.fetch_google_busy_snapshot` é **somente leitura** e já trata paginação, dados mínimos, recorrências, bloqueios, expiração e erros de rede de maneira conservadora. Durante a revisão, foi localizado um risco específico no cliente HTTP padrão Python: redirecionamentos (3xx) podem repassar cabeçalhos definidos pelo cliente, incluindo `Authorization: Bearer …`.

**Correção em `google_readonly.py`:**

- `_NoGoogleRedirect` impede todos os redirecionamentos antes que outro HTTP request seja construído.
- `_http_get_json` rejeita destino que não seja HTTPS, `www.googleapis.com`, caminho `/calendar/v3/calendars/...`, porta padrão e ausência de user-info.
- Apenas HTTP **200** pode ser processado como JSON. HTTP **206 Partial Content** ou outra resposta parcial **não pode virar “agenda vazia”**. Sem um documento válido/completo, o motor deve falhar fechado.
- Erros de redirecionamento, autenticação, rede e conteúdo são sanitizados; cabeçalhos e tokens não são escritos no retorno.
- `tests/test_google_transport_failclosed.py`: 20 casos adversariais sem rede, com resposta HTTP simulada.

**Limitação:** a barreira HTTP não supre OAuth, vínculo de calendários por clínica ou consistência transacional da escrita. Uma leitura GET integral **não é** autorização para gravar nem garantia de ausência de conflitos após a leitura.

## Incidente potencial 2 — JSON duplicado em webhook assinado

`integration_envelope.inspect_signed_webhook` já verificava HMAC-SHA256 sobre o corpo bruto e validava o roteamento do telefone por clínica. Entretanto, `json.loads` interpretava objetos que contivessem **chaves repetidas** usando comportamento implícito. Diferentes sistemas podem escolher valores diferentes para `phone_number_id`, `status`, `id` ou `object` — risco de contabilização e roteamento divergentes.

**Correção:**

- A verificação HMAC sobre os bytes ocorre **antes** da análise JSON, como antes.
- `json.loads(..., object_pairs_hook=_reject_duplicate_json_fields)` rejeita chaves repetidas em qualquer nível.
- O livro de comprovantes não recebe registros quando um payload assinado contém duas representações do mesmo campo.
- `tests/test_signed_webhook_duplicate_json.py`: 16 casos com HMAC fictício, incluindo clínica trocada, status conflitante e ausência de mutação no ledger.

**Limitação:** assinatura válida prova integridade com a chave da fixture, não prova identidade do paciente, consentimento, preço do provedor nem autorização de envio. A integração Meta real continua pendente.

## Reflexos nas cinco frentes

1. **Segurança**: menor risco de divulgação de credencial OAuth e de documentos com semântica ambígua.
2. **Agendamento e recuperação de vagas**: uma leitura HTTP parcial/redirect não pode ser tratada como disponibilidade comprovada. A confirmação continua em uma etapa distinta, com revalidação.
3. **Integrações**: mantém o leitor GET já existente e endurece o intake assinado; não cria webhooks públicos nem serviços novos.
4. **Cobrança**: evidências de entrega ambíguas não devem ser associadas a um paciente faturável. O modelo permanece **uma assinatura por clínica, com franquia e excedente de pacientes únicos atendidos**, nunca mensagem, palavra, token ou profissional.
5. **Captação**: a demonstração comercial pode evidenciar o controle sem alegar integração oficial, economia comprovada ou clínica conquistada.

## Evidências e lançamento

Reexecutar `cd nexus_integrado && python scripts/run_test_shards.py`. O CI da branch consolidada é a fonte do total de testes aprovado; não assumir um número antes da verificação.

**Gates externos continuam pendentes:** autenticação real Meta, OAuth por clínica, proteção de conflitos na escrita Google, segurança de produção, LGPD, banco de dados e backups, observabilidade e piloto formal autorizado. Nenhuma cobrança, envio ou acesso real foi iniciado.
