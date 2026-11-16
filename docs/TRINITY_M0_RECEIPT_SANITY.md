# NEXUS — conferência facultativa de consistência de recibos M0 (Trinity)

**Escopo exclusivo: QA offline, sem rede e sem acesso a provedores.** O utilitário `tools/trinity_m0_receipt_sanity.py` identifica, em um pacote JSON **sanitizado e fictício**, estágios ausentes, mistura de `run_id`/SHA, troca de slot ou oferta entre as duas decisões e confirmação na fronteira ou após vencimento. É um auxiliar de revisão da [matriz #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47), **não um novo gate para START, M0 ou G01–G10**, nem uma prova técnica de efeito real. Se não for útil à execução mínima, ignore-o.

Para usar apenas em cópia **local** de evidência previamente sanitizada: `python tools/trinity_m0_receipt_sanity.py /caminho/recibo-sintetico.json`. Para testes: `python -m unittest discover -s tests -p 'test_trinity_m0_receipt_sanity.py' -v`.

Formato: objeto com `run_id`, `source_sha` (40 hex), `environment` = `TEST`, e `events` como lista de objetos. Os valores de `stage` são `inbound`, `briefing`, `calendar_read`, `offer`, `selection`, `confirmation`, `revalidation`, `booking_commit`, `calendar_event_visible`, `patient_confirmation`. Cada evento recebe os mesmos `run_id` e `source_sha`, `outcome="observed"`, `occurred_at_utc` ISO8601 com fuso, `receipt_url` HTTPS para evidência sanitizada. Se o evento também contiver o campo **opcional** `environment`, o verificador rejeita divergência explícita em relação ao ambiente do pacote; a ausência desse campo por evento continua aceita para recibos legados. Isso somente identifica contradição documental e não autentica a origem do ambiente. Os eventos `offer`, `selection`, `confirmation` devem conservar `offer_ref` e `slot_ref` **opacos e fictícios**. A oferta declara `ttl_seconds=300` e `expires_at_utc` com fuso. Os detalhes originais e os dados pessoais não devem ser incorporados ao pacote.

O resultado pode ser `INCOMPLETE`, `INCONSISTENT` ou `CONSISTENT_FOR_HUMAN_REVIEW`; o campo `m0_homologated` **sempre é falso**. Mesmo um pacote consistente pode conter referências falsas ou incompletas e precisa de **verificação independente de fontes primárias reais** no mesmo ambiente, versão e execução. Nenhum `PASS` operacional é atribuído automaticamente. O código não chama WhatsApp, Google, PostgreSQL, Render, HTTP, GitHub nem SQL. A análise temporal de eventos correlacionados não substitui a inspeção de fence, claims e journals pelo custodiante.

A conferência facultativa também sinaliza um COMMIT declarado **no instante do vencimento ou depois** da oferta de 300 segundos, mesmo que a confirmação tenha ocorrido a tempo. A comparação entre instantes com fuso é documental e não prova quando a transação efetivamente foi gravada no PostgreSQL. Esta verificação não adiciona um campo obrigatório nem altera a regra do primeiro M0 em #47.

A conferência facultativa também assinala inversões de horário declarado entre as dez etapas do M0 (por exemplo, COMMIT antes da revalidação ou inbound depois da confirmação); aceita instantes equivalentes em UTC e UTC-03. **Isso só compara os horários informados no pacote**: não autentica clocks/fontes, não recebe recibo independente de abertura/fechamento da janela/fence e não distingue, sozinho, novo efeito tardio de callback legítimo. Uma sequência documentalmente consistente depois do prazo de uma janela continua exigindo conciliação primária pelo responsável; não é autorização, prova de quiescência nem M0 aprovado.

Não fazer upload de segredos, tokens, telefone, texto clínico ou dados de pacientes. Não incluir recebimento de aviso separado ao médico ou remarcação/cancelamento como condição para o primeiro M0; essas são etapas da homologação integral posterior. A visibilidade do evento no Calendar de TESTE e a confirmação ao paciente fictício permanecem no M0.

## Referência opcional de operação (15/11/2026)

Quando **dois ou mais eventos** já trouxerem o mesmo campo facultativo `operation_ref`, ele deve identificar a **mesma operação de agendamento** em todas essas declarações. Valores explícitos divergentes geram `INCONSISTENT / cross_operation_evidence`; campo presente mas vazio/inválido gera `INCOMPLETE / invalid_optional_operation_ref`. Esses valores não aparecem no resultado (apenas códigos de problema). Eventos sem o campo, ou um só evento com o campo válido, seguem admissíveis para **revisão humana**, sem autenticar vínculo causal. **Não é necessário acrescentar o campo para o primeiro M0; nenhum novo gate de execução ou aprovação é criado.** Se sistemas usam identificadores distintos para sessão e reserva, não os apresente como se fossem a mesma `operation_ref`.

Contagens globais `booking=1` e `calendar_write=staged:1`, como as observadas na v5, **não** comprovam que os dois registros pertencem à mesma execução/operação ou que houve evento no Google Calendar. Este cheque detecta apenas *contradições declaradas* no pacote; uma identificação igual, por si, não comprova proveniência, disponibilidade do serviço, custódia encerrada ou efeito remoto.

## Checagem de sintaxe de links (15/11/2026)

A presença de `receipt_url` somente conta como **link HTTPS sintaticamente plausível** se a URL declarar esquema `https`, autoridade/hostname não vazio e não contiver credenciais embutidas (`user:password@`). `https://`, `https://?token=...` e autoridades malformadas passam a gerar `INCOMPLETE / missing_sanitized_evidence_link` sem revelar a URL no resultado. Isso preserva os recibos legados com URLs HTTPS válidas e não acrescenta um novo campo obrigatório. Para executar os testes sintéticos do verificador e de links: `python -m unittest discover -s tests -p 'test_trinity_m0_receipt_*.py' -v`.

**Limitação essencial:** o verificador nunca acessa o link, verifica resposta HTTP ou autentica a fonte. Uma URL sintaticamente válida pode apontar para conteúdo falso, inacessível ou não correlacionado. Não promover M0, evento Google ou fechamento de v5 por este check. Os estados `staged` e `RUNNING` continuam sob reconciliação primária de Morpheus e as integrações seguem com Skynet.

### Ajuste conservador de URLs (15/11/2026, revisão independente A532)

O check sintático agora rejeita espaços no início/fim de `receipt_url`, porta HTTPS não numérica, porta fora da faixa 0–65535 ou porta zero. Mantém compatibilidade com HTTPS sem porta explícita e HTTPS com porta 443. O objetivo é não classificar como URL de evidência uma string evidentemente inutilizável; não faz requisições, não comprova a autenticidade ou disponibilidade do destino, não usa `receipt_url` como autorização e não confirma M0.

Casos sintéticos adicionais: `https://evidence.example:notaport/path`, `https://evidence.example:99999/path`, `https://evidence.example:0/path`, espaço à esquerda/direita e `https://evidence.example:443/path` como controle positivo. A validação continua limitada e **facultativa**, sem exigir novos campos nem introduzir gate pré-M0; `m0_homologated` permanece sempre `false`.


### Regressão adicional de links literais (15/11/2026, Trinity)

A checagem **facultativa** de `receipt_url` também recusa whitespace literal **no meio** da URL (host ou caminho), bytes de controle ASCII/C1 e barra invertida na autoridade/caminho, evitando um falso `CONSISTENT_FOR_HUMAN_REVIEW` para strings que não são URLs HTTPS sintaticamente plausíveis. Espaço codificado como `%20` permanece aceito **apenas sintaticamente**, assim como HTTPS:443. Seis testes sintéticos de regressão foram adicionados.

**Limites mantidos:** esta análise é local e documental; não abre links, não valida proveniência, não altera integrações, não executa V5/V6 e não decide START, M0, aprovação de clínica ou estado do Calendar. Um link plausível não é comprovante verificado.


### JSON com inteiro acima do limite do Python (16/11/2026)

O decodificador padrão de JSON do Python 3.11+ pode lançar `ValueError`, e não `JSONDecodeError`, para literais inteiros com mais dígitos que o limite configurado (normalmente 4.300). O CLI facultativo agora captura também esse `ValueError` e devolve `INCONSISTENT / unreadable_or_invalid_json` (exit 2), **sem ecoar valores, traceback ou caminho local**. Foram acrescentados testes determinísticos de erro simulado e de JSON real com inteiro excessivo quando o limite estiver ativo. Isso apenas corrige a robustez do leitor de arquivos locais: **não autentica evidências e não é gate do M0**.
