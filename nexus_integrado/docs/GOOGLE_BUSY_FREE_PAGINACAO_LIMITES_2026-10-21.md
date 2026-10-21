# NEXUS — Google: leitura paginada conservadora e limites de volume

**Data:** 21/10/2026. PR #25, ramo de pré-piloto **somente offline**. Nenhuma credencial ou dado real.

## Risco abordado

O leitor Google GET já detectava eventos com **mesmo ID e horário modificado** em páginas diferentes. No entanto, quando uma versão do evento estava `status=cancelled` ou `transparency=transparent`, a função geradora de bloqueios devolvia `None` antes de registrar a identidade daquele ID. O conjunto poderia retornar uma fotografia aparentemente válida mesmo recebendo versões incompatíveis de ocupado ↔ livre do **mesmo evento**. O cliente jamais deve inferir horário disponível de uma fotografia desse tipo.

Um segundo limite: mesmo com até 50 páginas e `maxResults=2500`, o consumidor poderia acumular um volume excessivo de eventos de uma só leitura antes de decidir que a agenda era confiável.

## Mudanças efetivas

- `google_readonly.py`: mantém um hash **por ID de origem** dos campos mínimos `status, transparency, start, end` para **todos** os eventos lidos, inclusive transparentes e cancelados.
- Se o mesmo ID reaparece com status, transparência ou intervalo diferente, a leitura é **rejeitada integralmente** com `CalendarReadOnlyError`. Nenhum snapshot é retornado nem é criada vaga.
- IDs de evento precisam estar presentes mesmo para os que não bloqueiam, com tamanho máximo de 2.048 caracteres. Eventos idênticos repetidos continuam deduplicáveis.
- Limita cada página a **2.500 itens**, conforme a consulta `maxResults` feita pelo próprio leitor.
- Limita cada consulta a **10.000 itens brutos** (configurável via `max_events`, validado de 1 a 100.000), contando também repetições, e rejeita tokens de próxima página com mais de 2.048 caracteres. Valor booleano não é aceito como inteiro de páginas ou itens.
- O hash guarda apenas campos operacionais mínimos; nomes, descrições e conteúdo clínico nunca são serializados no snapshot, erro ou documentação.
- `tests/test_google_busy_free_pagination_limits.py`: **21 novos testes** reproduzem alternância ocupado/transparente/cancelado, limite exato/excedido por página e entre páginas, IDs ausentes ou grandes, token longo, limites inválidos, deduplicação, separação de eventos diferentes e ausência de título de paciente no erro.

Esses limites são deliberadamente conservadores: uma clínica com calendário maior deve tratar a situação como `leitura não confiável`, obter janela menor ou revisar a integração; o sistema **não deve** anunciar que a agenda está vazia, liberar vagas ou confirmar reservas. Nenhum limite torna as páginas Google uma transação atômica: alterações invisíveis entre leituras ainda exigem releitura e proteção idempotente na escrita futura.

## Efeito nas seis frentes

1. **Segurança:** identidade do evento e resultados conflitantes não atravessam o gate silenciosamente.
2. **Agenda/cancelamentos:** sem fotografia consistente não oferecer vagas; cancelamento externo continua exigindo comprovação separada.
3. **Integrações:** fortalece o contrato Google GET, não modifica OAuth, Meta nem endpoints reais.
4. **Cobrança/custos:** falha de leitura, proposta e clique não são pacientes atendidos. Cobrança segue por clínica e pacientes únicos efetivamente atendidos; custo de mensagens continua interno.
5. **Captação B2B:** demonstrar apenas testes em dados fictícios, sem alegar redução mensurada de faltas ou Google ativo.
6. **Paciente/profissional:** manter enquetes e segunda confirmação explícita; briefing só com motivo, primeira consulta/retorno e exames/quais, observações e histórico em outras abas.

## Não fazer automaticamente

Não integrar Google real nem Meta real, não habilitar escrita no calendário, não liberar piloto, não emitir faturas, não contatar pacientes ou clínicas, não fazer merge na `main`, não alterar o Render e não modificar NÁUTILOS. Ainda são necessários OAuth próprio, autorização por clínica, webhook oficial, proteção de credenciais, escrita Google transacional/idempotente, LGPD, auditoria, backup e aprovação humana.

**Evidência:** validar a regressão total no GitHub Actions do último commit candidato, sem inferir sucesso apenas porque os arquivos foram enviados.
