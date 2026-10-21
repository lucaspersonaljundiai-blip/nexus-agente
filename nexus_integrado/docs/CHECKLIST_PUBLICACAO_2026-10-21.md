# Gate de publicação NEXUS — checklist de validação

**Não autorizar produção a partir deste documento.** A pontuação atual deve ser considerada 0/9 de integração externa validada até que existam evidências independentes de cada controle.

- [ ] WhatsApp Cloud API oficial com chaves no cofre e webhook assinado com replay protegido
- [ ] OAuth Google próprio por clínica com menor escopo e teste de revogação
- [ ] Leitura e escrita na agenda separada de testes, confirmação explícita e reconciliação
- [ ] Isolamento de tenant e autorização por perfil comprovados por testes no servidor
- [ ] Persistência transacional de produção, migração e controle de concorrência
- [ ] Backup restaurado, retenção e métricas RPO/RTO comprovadas
- [ ] LGPD: documentação das bases legais, consentimentos quando aplicáveis, política de retenção e atendimento ao titular
- [ ] Logs/alertas sem dados médicos, runbook de incidente, pausa/reversão segura
- [ ] E2E fictício com falhas adversas, aprovação humana e piloto consentido

A branch de integração não deve ser mesclada automaticamente; use a revisão do PR e o CI antes da liberação. Não comprar assinaturas, contratar serviços ou contatar pacientes sem autorização.
