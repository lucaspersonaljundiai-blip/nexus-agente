# Trinity | P0 — contrato de solicitante e contato para o piloto fictício

**24/10/2026 (~09h BRT).** Handoff pedido pela Skynet no PR #87, comentário 6383937008. Complementa o contrato de confirmação e a custódia Meta publicada pela Skynet; não executa nem substitui a implementação dela. **Somente clínica fictícia, participantes consentidos e recursos de teste.** A definição clínica e de produção permanece fora deste aceite.

## Decisão de identidade e escopo de negócio

- **contact_ref:** pseudônimo opaco da origem de transporte, isolado por `clinic_id + channel_ref` e derivado/verificado pela custódia de ingresso da Skynet. É contato no canal, **não identidade clínica**, paciente, CPF, prontuário, titular de reserva, mandato nem autorização de Google WRITE. Um `context.from` citado/encaminhado não é a identidade do remetente.
- **request_ref:** identificador opaco imutável de **uma solicitação CREATE**, gerado no servidor e relacionado ao contato/canal/clínica; reentregas da mesma solicitação preservam seu ID e não abrem pedido novo. Outro agendamento voluntário é novo pedido e exige sua própria confirmação.
- **patient_ref:** para CREATE próprio na demonstração, identificador interno **novo, prospectivo e distinto** do contato/pedido, com `patient_state=unverified_prospective`. Não buscar, unir ou promover automaticamente um paciente já cadastrado por WhatsApp, nome ou outros metadados; não gerar acesso a prontuário. Dados e nomes da apresentação são fictícios.
- **acting_for:** `self` no caminho automático do piloto. Reservar para outra pessoa (`third_party`) fica **bloqueado e encaminhado a humano**, aguardando política e prova de representação separadas. `reschedule` / `cancel` não são autorizados por este contrato de CREATE.
- **Segurança:** confirmação da conversa não equivale a consentimento clínico, aceite de tratamento ou delegação administrativa. Pré-condição para contato externo com os quatro participantes continua sendo a autorização expressa e comprovada dos envolvidos conforme #78.

## Contrato de três registros (auditáveis somente com leituras independentes confiáveis)

1. **REQUEST:** `clinic_id, channel_ref, contact_ref, request_ref, patient_ref, patient_state, acting_for, operation`. Apenas `operation=create, acting_for=self, patient_state=unverified_prospective` nesse piloto.
2. **OFFER / Fonte A:** `clinic_id, channel_ref, contact_ref, request_ref, patient_ref, offer_ref, service_ref, slot_ref`, mais a seleção/horário, validade, versão/configuração clínica aprovada, command hash e estado de envio persistidos **pela Skynet em fonte autenticada e imutável**. O pacote estrutural Trinity contém apenas o subconjunto de identidade; NÃO verifica horário, serviço, expiração, aprovação nem envio.
3. **CONFIRMATION / Fonte B:** `clinic_id, channel_ref, contact_ref, request_ref, patient_ref, offer_ref, inbound_event_ref, source_message_ref, patient_action`. A Skynet deve verificar a assinatura do ingress nos bytes originais, destino/clinica, remetente **atual** e recibo imutável; correlacionar seleção e `explicit_confirm` à mesma oferta realmente enviada, ainda válida, pela mesma pessoa de contato. HMAC sozinho não prova a vontade de confirmar. O campo `patient_action` precisa decorrer de interpretação auditável do ato, não de texto arbitrário copiado do payload.

Em todos os registros, `clinic_id, channel_ref, contact_ref, request_ref, patient_ref` precisam ser idênticos; `offer_ref` da confirmação coincide com a oferta. Os quatro identificadores contact/request/patient/offer são distintos. O identificador de evento ingress não deve confundir-se com ID da mensagem. Esta comparação por igualdade **não autentica** a fonte nem substitui transações, escopos, timestamps de servidor e ledger da Skynet.

## Máquina de estados esperada — sem implantação

`request_created` → `offer_issued_and_sent` (prova de emissão e política aprovada) → `selection_bound` → `explicit_confirmation_received` (mesmo contato/oferta e validade) → `availability_revalidated` → `CREATE_claimed` → `Google_WRITE_reconciled` → `confirmed` (somente depois do ACK confiável).

Mudança de contato/canal/clínica; pedido/offer distintos; `patient_ref` inventado de cadastro clínico; proxy; política revogada; seleção ou confirmação ambíguas; tentativa de acesso a booking anterior somente por WhatsApp; COMMIT/ACK incerto; evento/meta apenas citado/encaminhado: **fail closed/unknown + reconciliação ou humano**, sem declarar reserva concluída, sem liberar ocupação e sem POST automático.

Para remarcação ou cancelamento após a reserva, exigir **capacidade/desafio novo, vinculado a booking+operação+canal/contato sob custódia**, e revisão de autorização; o fato de possuir o mesmo contato não basta. Os fluxos e ChangeStore são responsabilidade Morpheus/Skynet, não o checker Trinity.

## Testes offline desta entrega — critérios de forma, não operação

Arquivos exclusivos da Trinity:
- `nexus_integrado/trinity_contact_request_review_contract.py`
- `nexus_integrado/tests/test_trinity_contact_request_review_contract.py`

Comando: `cd nexus_integrado && PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p 'test_trinity_contact_request_review_contract.py' -v`.

**Resultado local da rodada: 10/10 métodos PASS**, incluindo troca de contato, vazamento interclínicas, troca de canal, offer/request/patient divergentes, proxy, operação não CREATE, confirmação não explícita, alias de IDs, campos inesperados e recibos confundidos. Também há teste que **propositadamente passa com documentos todos falsificados mas coerentes**, demonstrando que a validação é insuficiente para autenticação. Hashes Git blob conferíveis: código `d5d0f559efcb3d926f045e8588df6e6d0f4b2736`; testes `482314f2146ed09fd767b5000f1ca8c62f970ba1`.

## Handoff e limite de aceite

**Skynet:** converter política em registros imutáveis, conexão de ingress→request→offer→confirmação em branch própria, controlar exclusão concorrente e Google/Meta/PG; `default-off` até provas e autorizações. Não reutilizar o checker de forma como autorização.

**Morpheus:** mapear os campos reais do roteiro dos quatro participantes para o contrato, sem criar suposto paciente real, e verificar desafios de remarcação/cancelamento. **Analista:** validar a decisão de escopo do piloto e encaminhar divergências, se houver. **Trinity:** auditar evidência independente e atualizar a matriz #47 sem alterar donos de implementação.

**Pendente:** backend produtor efetivo, autenticação independente A/B, aplicação em PostgreSQL de testes, privacidade/retencão/ACL, aprovação humana da configuração, Google WRITE delegado, WhatsApp de teste, cenários de concorrência e o teste com quatro participantes. **Nenhum dos dez gates E2E da #47 foi comprovado por este trabalho.** Não houve migração, deploy, mensagens, contatos, acesso a pacientes ou custo.
