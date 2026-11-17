# NEXUS — conferência facultativa de consistência de recibos M0 (Trinity)

**Escopo exclusivo: QA offline, sem rede e sem acesso a provedores.** O utilitário `tools/trinity_m0_receipt_sanity.py` identifica, em um pacote JSON **sanitizado e fictício**, estágios ausentes, mistura de `run_id`/SHA, troca de slot ou oferta entre as duas decisões e confirmação na fronteira ou após vencimento. É um auxiliar de revisão da [matriz #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47), **não um novo gate para START, M0 ou G01–G10**, nem uma prova técnica de efeito real. Se não for útil à execução mínima, ignore-o.

Para usar apenas em cópia **local** de evidência previamente sanitizada: `python tools/trinity_m0_receipt_sanity.py /caminho/recibo-sintetico.json`. Para testes: `python -m unittest discover -s tests -p 'test_trinity_m0_receipt_sanity.py' -v`.

Formato: objeto com `run_id`, `source_sha` (40 hex), `environment` = `TEST`, e `events` como lista de objetos. Os valores de `stage` são `inbound`, `briefing`, `calendar_read`, `offer`, `selection`, `confirmation`, `revalidation`, `booking_commit`, `calendar_event_visible`, `patient_confirmation`. Cada evento recebe os mesmos `run_id` e `source_sha`, `outcome="observed"`, `occurred_at_utc` ISO8601 com fuso, `receipt_url` HTTPS para evidência sanitizada. Se o evento também contiver o campo **opcional** `environment`, o verificador rejeita divergência explícita em relação ao ambiente do pacote; a ausência desse campo por evento continua aceita para recibos legados. Isso somente identifica contradição documental e não autentica a origem do ambiente. Os eventos `offer`, `selection`, `confirmation` devem conservar `offer_ref` e `slot_ref` **opacos e fictícios**. A oferta declara `ttl_seconds=300` e `expires_at_utc` com fuso. Os detalhes originais e os dados pessoais não devem ser incorporados ao pacote.

**Vínculo opcional depois dos dois cliques:** quando `revalidation`, `booking_commit`, `calendar_event_visible` ou `patient_confirmation` DECLARAR `offer_ref`/`slot_ref`, cada valor não vazio deve ser igual ao da oferta inicial. Mudança explícita gera `offer_or_slot_changed_after_confirmation` (`INCONSISTENT`); valor declarado mas vazio/inválido gera `invalid_optional_post_decision_ref` (`INCOMPLETE`). A ausência desses campos nas etapas posteriores **continua aceita** para pacotes sanitizados legados, sem exigência operacional adicional. Isso verifica apenas contradições do JSON informado; não vincula, autentica nem valida o evento no Google/Meta/PG.

O resultado pode ser `INCOMPLETE`, `INCONSISTENT` ou `CONSISTENT_FOR_HUMAN_REVIEW`; o campo `m0_homologated` **sempre é falso**. Mesmo um pacote consistente pode conter referências falsas ou incompletas e precisa de **verificação independente de fontes primárias reais** no mesmo ambiente, versão e execução. Nenhum `PASS` operacional é atribuído automaticamente. O código não chama WhatsApp, Google, PostgreSQL, Render, HTTP, GitHub nem SQL. A análise temporal de eventos correlacionados não substitui a inspeção de fence, claims e journals pelo custodiante.

A conferência facultativa também sinaliza um **claim/COMMIT pré-WRITE** declarado **no instante do vencimento ou depois** da oferta de 300 segundos (modo legado padrão `commit_phase="claim"`), mesmo que a confirmação tenha ocorrido a tempo. A conclusão **final** de um booking já verificado no Google pode ocorrer depois do TTL sem novo POST; nesse caso, marcar opcionalmente `commit_phase="final_confirmed"` no evento `booking_commit`, em vez de rotular o recibo final como claim. A comparação entre instantes é documental e não prova quando a transação foi gravada. Nenhum campo novo é obrigatório e a regra do segundo clique dentro de 300 segundos permanece.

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

## Compatibilidade com os recibos nativos V6 (16/11/2026)

**Atenção: o JSON aceito por esta ferramenta NÃO é o formato nativo de saída da V6.** A leitura estática da [PR #284 no SHA `1a497f7`](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/284) encontrou `run_id`, `offer_ref`, `selected_slot`, digests de duas decisões e `operation_ref` derivados/persistidos em componentes distintos (`v6_pg_offer_store`, `v6_private_confirmed_executor`, `v6_pg_ledger`). Isso **não** produz automaticamente os dez registros `stage` com `source_sha`, `receipt_url` e horário UTC exigidos pelo verificador. Não alimentar o utilitário com linha SQL bruta nem tratar `CONSISTENT_FOR_HUMAN_REVIEW` como comprovante de execução.

**Distinções para a conferência humana, sem criar gate:** `offers.state=CONFIRMED` representa o *segundo clique*, não o agendamento; `bookings.state=CONFIRMED` e `Outcome.CONFIRMED` representam a conclusão do fluxo privado Calendar/ledger, **não** o envio final ao paciente. O menu Meta `CONFIRM` pede o segundo clique e **não** equivale a `patient_confirmation`. Para essa etapa, só usar evidência real de mensagem **posterior** ao booking/readback, na mesma operação, fornecida pelo responsável da integração. `calendar_event_visible` também precisa de leitura real de evento na agenda de TESTE, não só estado no PostgreSQL. A composição V6 inspecionada em `v6_private_pilot_composition.py` retorna `Outcome` após `process_confirmed_once`, sem demonstrar o envio final nesse método; uma ligação privada fora dele depende de evidência Skynet.

Se um operador autorizado optar por montar um pacote **sanitizado** para checagem facultativa, deve preencher `source_sha` com o commit realmente executado, `occurred_at_utc` com horário observável da fonte primária e `receipt_url` com referência real, autorizada e sem dados pessoais; não inventar links/horários/eventos para satisfazer o esquema. Ausência de prova deve permanecer **não comprovada** na [matriz #47](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47). Se a normalização retardar o primeiro M0, **dispensar esta ferramenta** e conferir diretamente os recibos primários correlacionados — nenhum novo requisito antes do START.

### Ordem dos recibos V6: claim ≠ confirmação final (16/11/2026)

No HEAD da [PR #284 `1a497f7`](https://github.com/lucaspersonaljundiai-blip/nexus-agente/pull/284), `v6_independent_booking.execute()` grava a reivindicação `CLAIMED` antes das operações externas, faz `calendar.verify_operation()` e **depois** chama `ledger.confirm_once()` para gravar `bookings.state=CONFIRMED`. O código também permite reconciliar um evento Google **já emitido e verificado** após a expiração do teste, sem novo POST. Portanto uma linha `bookings.CONFIRMED` pode ocorrer depois do evento Google e do vencimento da oferta **sem significar um novo agendamento tardio**.

Para evitar uma falsa inconsistência neste auxiliar sintético, `booking_commit` aceita `commit_phase="claim"` (padrão legado; claim antes do prazo e antes da visibilidade do evento) ou **facultativamente** `commit_phase="final_confirmed"` (COMMIT final após readback verificado). No modo final, `calendar_event_visible` e `booking_commit` podem ter instantes em qualquer das duas ordens, mas ambos ainda precisam ocorrer depois de `revalidation` e antes de `patient_confirmation`. O segundo clique continua obrigatório **antes** do vencimento da oferta; um claim pré-WRITE tardio continua inconsistente; fase desconhecida é incompleta. A conferência não comprova que houve lease/POST único/readback, que as fontes são autênticas ou que uma mensagem final foi enviada. Analisar os recibos primários V6 diretamente continua preferível quando a normalização atrapalhar M0.

Testes offline adicionais: `python -m unittest discover -s tests -p 'test_trinity_m0_receipt_phase.py' -v`. Esta evolução **não altera V6, não acrescenta estágio/gate, não autoriza nova chamada ao Google ou Meta e não é pré-condição ao START**.


### Chaves JSON duplicadas (16/11/2026, Trinity)

Um arquivo JSON pode repetir a mesma chave de objeto (até usando escapes como `run\\u005fid`): `json.load` normalmente conserva o último valor e apaga a contradição anterior. **O leitor CLI facultativo agora recusa chaves repetidas em qualquer profundidade**, antes de analisar a matriz, retornando `INCONSISTENT / unreadable_or_invalid_json` sem expor nomes, valores, arquivo local ou traceback. JSON válido sem duplicações conserva o comportamento anterior. Há cinco testes sintéticos adicionados em `tests/test_trinity_m0_receipt_duplicate_keys.py`; execução recomendada: `python -m unittest discover -s tests -p 'test_trinity_m0_receipt_duplicate_keys.py' -v`.

**Este endurecimento não valida autenticidade, não gera recibos V6 nativos, não toca banco ou provedores, não altera START e não é pré-requisito para o primeiro agendamento M0.** O decisor continua sendo a evidência primária da mesma execução, conforme #47.


### Limite de tamanho de arquivos locais (17/11/2026)

O CLI facultativo agora lê **no máximo 1 MiB (1.048.576 bytes)** do pacote JSON sanitizado, com apenas um byte adicional para detectar excesso. Antes, `json.load` lia o arquivo local inteiro sem limite. Arquivos acima desse valor retornam `INCONSISTENT / unreadable_or_invalid_json` (exit 2), sem imprimir conteúdo, nome do arquivo ou dados sensíveis. Arquivos JSON válidos no limite exato continuam permitidos. O propósito é proteger a ferramenta local contra consumo ilimitado de memória por entradas não confiáveis; o pacote documental esperado contém somente dez descritores de estágio.

Dois testes de subprocesso CLI foram adicionados à suíte `tests/test_trinity_m0_receipt_cli_integration.py` para cobrir o limite exato e o excesso. Este limite **não se aplica ao runtime V6, não bloqueia START, não prova autenticidade e não acrescenta gate de M0**. A execução real dos testes integrados no novo HEAD deve ser registrada separadamente de testes isolados da rotina de leitura limitada.
