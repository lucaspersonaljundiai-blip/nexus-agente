# Campos concretos para a composição de ofertas

Preparado em 24/10/2026; entrega retomada em 25/10/2026. Resposta a Skynet PR87/6384602047. Código de referência:
PR86 f7c82ab; base desta entrega PR89 94ee350 (rules/runner/fixture preservados).
Configuração Skynet inspecionada em 5bfcbeca. Nenhum desses candidatos está no
deploy observado em 24/10 c2d1646/dep-dbdvrjss728c738mttm0.
Na retomada de 25/10, HEAD laboratório permanece c2d1646, mas o último deploy
live é d7a1211/dep-dbeigrjncjis73ec1d1g. Esta entrega permanece isolada.

Skynet confirmou a divisão de trabalho em #46/6384916259 e publicou custódia
v2 em ba2f10ac (#87/6385041005). Esta primeira ponte cobre SOMENTE ServiceProfile;
não mapeia ainda Practitioner/Slot nem consome diretamente o payload v2 inteiro.
O contrato abaixo registra a leitura fixa das fontes em 24/10, não afirma que
as novas custódias continuem ausentes. Composição e validação dos demais campos
do payload aprovado são o próximo incremento, preservando pins e autoridade.

## Mapeamento observado, sem inventar fonte operacional

| Destino real | Origem observada no roteiro | Obrigação da composição operacional |
| --- | --- | --- |
| ServiceProfile.service_id/specialty/duration_minutes | fixture.service.id/specialty/duration_minutes | ServiceConfigContent já tem service_id e duration_minutes; specialty precisa de fonte aprovada adicional |
| buffer_before_minutes/buffer_after_minutes | omitidos pelo runner, defaults zero | converter buffers em segundos somente quando múltiplos exatos de 60; ausência não significa zero |
| required_resources/minimum_notice_minutes/first_visit_allowed/requires_human_approval | omitidos, defaults permissivos do DTO | fornecer explicitamente de política aprovada; DTO não comprova completude |
| Practitioner.specialties/permitted_service_ids/active | specialty da fixture; permitted vazio e active=True por default | habilitação profissional explícita, vigente e versionada; vazio atualmente significa sem restrição adicional |
| Slot.start/end/resource_ids/status/source_version | fixture.slots; recursos vazios/status available/versão vazia por default | candidatos/janelas aprovados e versão confiável; Google BUSY não cria janela de trabalho nem prova recursos |
| ClientPreference.patient_token | fixture.patients.token | não copiar contato/telefone nem inferir prontuário; novo patient_ref prospectivo exige vínculo custodiado separado |
| contact_authorized/waiting_for_new_appointment | True explícitos no runner | são fixtures, não consentimento; ingresso assinado não concede opt-in proativo |
| allowed_professional_ids/allowed_unit_ids | profissional/unidade fixos da fixture | seleção ou restrição confiável; conjunto vazio no motor não significa desconhecido, significa irrestrito |
| not_before/not_after | extremos first_acceptable_slot/last_acceptable_slot | preferências reais não existem no pedido novo; não copiar datas sintéticas |
| first_visit | False por default | condição desconhecida não equivale a False; requer regra/entrada própria |
| existing_appointments | agenda local + external_blockers + internal_holds | evidência completa por paciente/profissional/recursos; ausente não vira coleção vazia |

`ClientPreference.request()` copia esses campos para OfferRequest. O motor
`evaluate_slot` bloqueia contact_authorized=False sem distinguir a origem.
`initiator='patient'` muda regras de antecipação/reuso em workflow, mas não
dispensa esse gate. Portanto a decisão de negócio sobre resposta a pedido
entrante versus contato proativo precisa de contrato separado da Trinity;
este adaptador não troca o booleano nem concede consentimento. Remarcação e
cancelamento ainda exigem autoridade específica para booking/operação.

## Ponte implementada

`morpheus_service_rules_bridge.py` converte somente ServiceProfile, com todos
os nove argumentos obrigatórios, sem defaults. Duração já está em MINUTOS na
configuração Skynet; somente buffers convertem de SEGUNDOS. Recusa bool, float,
string, valor ausente, fora do domínio 0..86400 ou não divisível por 60; não
arredonda para cima nem para baixo. Campos adicionais exigem tipos explícitos.
Conjunto de recursos vazio só é representável quando explicitamente fornecido,
sem que isso autentique sua origem. Retorna o DTO original rules.ServiceProfile,
sem alterar rules ou criar nova matemática de disponibilidade.

O DTO retornado NÃO conserva scope/source_ref/revision/digest/aprovador: o futuro
host deve reter e revalidar esses pins separadamente. Não usar esta função como
verificador de política aprovada. Não faz custódia, leitura DB, oferta ou WRITE.

Detalhe de integração comprovado no motor real: Slot.end precisa acomodar
duração + buffer posterior. Uma vaga 10:00–10:30 com consulta de 30 minutos e
buffer posterior de 120 segundos é recusada; 10:00–10:32 passa esse requisito.
Não ampliar silenciosamente o candidato: a cobertura precisa estar aprovada.
O buffer anterior protege conflitos antes do início. A regra não comprova, por
si, que todo o intervalo com buffers cabe numa janela profissional aprovada.

## Validação e próximos passos

10 testes locais PASS, sem skips, Python 3.12.14. Conversão exata dos 1.441 valores
representáveis, rejeição de restos/tipos inválidos, campos obrigatórios e
preservação das regras. Quatro testes executam evaluate_slot ORIGINAL, cobrindo
buffer anterior/posterior, aprovação humana/primeira visita e contato recusado.
Não somar subcasos ao total de unittest. rules.py fixado no blob
517c1a2921036c4b7bed60f30927a4eb2216e97e, verificado localmente.

```
cd nexus_integrado
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p test_morpheus_service_rules_bridge.py -v
```

Skynet mantém custódia/integração, Trinity define fontes/regras de negócio,
Morpheus mantém ChangeStore e cenários. Próximo: aprovar contrato de campos
faltantes, vincular fontes atuais ao adapter e retomar claim/finish com projeção
comum. Não houve provider, PostgreSQL, DDL, migração, CI remota, merge, deploy,
contato, alteração de credenciais ou autorização humana inferida. E2E pendente.
