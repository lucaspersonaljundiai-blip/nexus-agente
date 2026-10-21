# NEXUS — Revalidação de credenciais e fronteira HTTP ambígua (offline)

**Data:** 21/10/2026. Entrega ao candidato consolidado do PR #25 em rascunho. **Não é uma autenticação para produção.**

## Riscos mitigados

### 1. Requisições JSON interpretáveis de formas distintas

O `scheduling_server.py` local usava `json.loads` sem uma política explícita para nomes de propriedades duplicados. O interpretador Python aceita a última ocorrência de um nome; outra camada poderia aceitar a primeira. Valores não JSON como `NaN`, `Infinity` ou `-Infinity` também eram aceitos por padrão.

Agora `_decode_request_json`:
- recusa chaves repetidas em **qualquer profundidade** via `object_pairs_hook`;
- recusa números não finitos e corpos cujo topo não seja um objeto JSON;
- aplica a validação antes de executar operações por clínica;
- não devolve o corpo original, paciente ou segredo ao cliente nos erros.

### 2. Credencial revogada depois da leitura inicial

O servidor fazia a verificação de `AccessStore.authenticate` na chegada e depois lia o corpo da requisição, o que criava uma janela na qual uma credencial local poderia ser revogada ou expirar **durante** a leitura e ainda assim executar uma operação. Agora, após a leitura e antes de chamar `SchedulingService.execute`, autentica **a mesma credencial** novamente e exige que identidade, clínica e papel coincidam com os da primeira autenticação. Bloqueia com HTTP 401 caso a autenticação mude ou deixe de ser válida.

**Limite:** a revalidação reduz a janela de risco, mas não é uma garantia atômica entre revogação e mutação do agendamento; somente uma autorização transacional no servidor com controle de credenciais e política de produção resolveria isso integralmente.

### 3. Cabeçalhos HTTP duplicados ou contraditórios

O handler HTTP agora rejeita mais de um `Authorization`, `Content-Type` ou `Content-Length`; rejeita **qualquer** cabeçalho `Transfer-Encoding`, inclusive vazio; recusa múltiplos `Host` ou `Origin`. Se um `Origin` for fornecido, deve corresponder **exatamente** ao `Host` local autorizado, não apenas a outro alias de loopback. Isso elimina divergências evitáveis entre parsers/proxies em uma demonstração local.

**Não expor a API local diretamente à internet nem supor proteção suficiente contra ataques de request smuggling em infraestrutura distribuída.** O NEXUS requer proxy HTTPS, parser padronizado, rate limits, firewall, identidade externa, MFA, gestão de segredos e testes de infraestrutura específicos antes de operar com clínicas reais.

## Cobertura nova

- `tests/test_scheduling_http_strict_boundary.py`: **17 testes** em servidor HTTP loopback real e serviço de gravação fictício: JSON aninhado/duplicado, `NaN`/`Infinity`, corpo não objeto, bloqueio de identidade revogada ou vencida entre verificações, sem vazamento de token e controle de execução.
- `tests/test_scheduling_http_header_ambiguity.py`: **17 testes** contra cabeçalhos duplicados, `Host`/`Origin` incompatíveis, `Transfer-Encoding`, ausencia de `Host`, autenticação ausente e aceitação de origem local exata.
- Todas as ações de teste permanecem fictícias: **zero** Google/Meta, pacientes, faturas ou envio WhatsApp. O projeto NÁUTILOS não foi alterado.

## Incidência nas seis frentes

1. **Segurança multi-clínica:** vinculação de identidade do token à clínica e papel revalidada imediatamente antes da ação.
2. **Agenda/cancelamentos/vagas:** nenhuma ação do handler ocorre quando o token é revogado ou o corpo é ambíguo.
3. **Integração:** preparação de uma fronteira local mais estrita; OAuth Google e webhook Meta de produção ainda não implementados.
4. **Cobrança:** o processamento HTTP não cria pacientes faturáveis por clique, mensagem, agendamento ou erro; preços seguem por clínica + **pacientes únicos atendidos pelo assistente**, sem cobrança por mensagem/profissional.
5. **Captação B2B:** demonstração estritamente fictícia e consentida; nenhum envio de contatos comerciais.
6. **Paciente/profissional:** enquetes e confirmação explícita preservadas; briefing somente com motivo, primeira consulta/retorno, exames/quais, histórico separado.

## Bloqueios para piloto real

Ainda faltam autenticação OIDC/OAuth corporativa por clínica, MFA e gestão de sessões/revogação entre serviços, isolamento por tenant no banco e segredos, escrita Google segura, configuração Meta e números oficiais, consentimento/LGPD e retenção, backups, auditoria independente, monitoração, testes de carga e aprovação humana de piloto.

**Estado do código:** PR #25 (draft), `main` e Render inalterados; sem merge, deploy, Google real, Meta real ou uso de prontuários.
