# NEXUS — Relatório técnico da continuação: fila transacional

**Data:** 20/10/2026  
**Entrega:** versão de demonstração LOCAL com enfileiramento e recuperação de ofertas de antecipação.  
**Situação:** código implementado, testes locais executados. Não implantado em clínica real.

## Resultado confirmado

- **773 testes aprovados** por `python run_tests.py`: **231 históricos** e **542 atuais**, saída `OK` nos dois grupos. Na entrega anterior, o total era 752 (231 + 521). Foram acrescentados **21 testes**.
- Regressão: 30 vagas de cascata e comportamento de múltiplos profissionais/serviços continuam cobertos pela suíte pré-existente; nenhum agendamento real foi manipulado.
- Simulação da cascata: **1 cancelamento → 2 antecipações → 1 novo encaixe**, sem somar as antecipações como receita nova.
- Simulação de falhas na entrega: 3 claims da mesma proposta, dos quais 2 pedidos ao **provedor fictício**, com 1 aceite único e 1 ACK local de handoff depois de reiniciar o motor. Envio real de mensagens: **zero**.

## Avanços desta rodada

1. **Fila `cascade_outbox` transacional por clínica**: registro no mesmo commit SQLite que produz a proposta; sem fila só em memória ou dependência do retorno HTTP.
2. **Retirada concorrente com lease**: cada retirada fornece um identificador de lease aleatório; dois processos competindo não retiram a mesma oferta simultaneamente. Depois do vencimento do lease, outro processo pode recuperá-la. Leases antigos não podem registrar ACK.
3. **Trava de duplicidade**: chave `(clinic_id, offer_id)`; ACK idempotente; falha de transporte pode devolver a oferta à fila. **A idempotência de entrega ao destinatário exige cooperação do provedor externo e não foi demonstrada com WhatsApp real.**
4. **Revalidação de ofertas**: consentimento revogado, calendário alterado, snapshot de vaga trocado, expiração, recusa e agendamento original diferente retiram a oferta da fila ou exigem novo processamento.
5. **Sem segunda notificação para enquete ativa na interface**: oferta já preparada manualmente pode ser usada para a vaga, mas não vira nova mensagem pendente.
6. **Migração aditiva**: a tabela nova não substitui agenda, histórico ou documentos anteriores. Propostas preexistentes da cascata podem ser reconciliadas sem apagar o banco.
7. **API HTTP local com autorização de operador/admin**: rotas `outbox_status`, `outbox_claim`, `outbox_ack` e `outbox_release`, sem exibir dados reais e sem conectores externos.
8. **Demonstração de falhas**: `demo_outbox_recovery.py` reproduz falha anterior à aceitação, crash após aceitação simulada, reinício e retry com deduplicação simulada.

## Principais arquivos

- `nexus_adaptacao/cascade_outbox.py` — fila, claims, leases, ACK e retry.
- `nexus_adaptacao/cascade.py` — registro automático e revalidação integrada à cascata.
- `nexus_adaptacao/scheduling_service.py` + `scheduling_server.py` — rotas autenticadas exclusivamente locais.
- `tests/test_cascade_outbox.py` — robustez, concorrência entre processos, migração, consentimento e isolamento.
- `tests/test_cascade_outbox_api.py` — contrato HTTP, autorização e segurança de origem.
- `tests/test_outbox_recovery_demo.py` — demonstração de recuperação end-to-end com provedor fictício.
- `README_OUTBOX.md` — semântica, execução, riscos e integração futura.

## Como testar

Requer Python 3.11+ e não requer conexão com a internet.

```bash
python run_tests.py
python demo_cascata.py --directory ./novo_demo_cascata
python demo_outbox_recovery.py --directory ./novo_demo_outbox
```

Use pastas novas para cada demonstração. Bancos existentes não são apagados automaticamente. O SQLite armazena **somente dados inventados** nesses exemplos. Evite publicar arquivos SQLite ou credenciais.

## Limites que NÃO podem ser omitidos ao vender ou implantar

- `handed_off` indica que o **transporte hipotético** aceitou a solicitação, não que a mensagem foi enviada, entregue ou lida. O código do pacote não possui WhatsApp real, número telefônico, webhook ou um daemon 24/7.
- A integração ao Google Agenda é ainda simulada/não conectada em produção; nenhum evento foi editado no Google.
- Mesmo com SQLite transacional, não há reserva atômica com agendas remotas. Antes de operação real são necessários OAuth, leitura fresca/ETag, escrita autorizada, tratamento de conflitos, reconciliação, bloqueio de recursos e rollback/compensações.
- O acesso HTTP é restrito a `127.0.0.1` e **não deve ser aberto à internet**. Segurança de produção exige HTTPS, autenticação de serviço e paciente, gestão de segredos, permissões por clínica/profissional, auditoria e controles LGPD.
- Um provedor remoto pode aceitar o envio e o processo cair antes de gravar ACK local. Sem idempotência fornecida pelo serviço remoto, o reenvio poderá duplicar mensagens. O provedor fictício apenas simula essa proteção.
- Não há inferência calibrada de probabilidade de aceitação nem cálculo de lucro incremental comprovado.

**Próximo trabalho recomendado:** conector de calendário separado e seguro, orquestração do worker, transporte oficial com webhooks/consentimento e teste em infraestrutura isolada. Dependem de credenciais/autorização e de execução externa (Work ou ambiente próprio). NÁUTILOS permanece intocado.
