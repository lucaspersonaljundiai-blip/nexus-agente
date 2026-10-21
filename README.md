# Assistente NEXUS para Clínicas de Atendimento Especializado

## Estado do desenvolvimento — 21/10/2026

O **NEXUS** é um assistente de agendamento e atendimento para clínicas multiespecialidades (medicina, odontologia, fisioterapia e outras). O objetivo é reduzir horários ociosos, auxiliar remarcações e manter o profissional informado apenas quando necessário. O código desta branch é **offline/simulado, não um atendimento clínico operacional**.

**Pacote de revisão consolidado:** reúne o motor protegido das cinco frentes e um demonstrador web *somente leitura*, com exemplos fictícios, anteriormente mantido separadamente no PR #8. Consulte [Roteiro de consolidação](nexus_integrado/docs/CONSOLIDACAO_REVIEW_2026-10-21.md).

**Verificação inicial da branch:** [1.750 testes aprovados em 57 módulos](https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39580100182), incluindo os seis testes do demonstrador. Esse resultado comprova regressão offline, **não** aprova implantação real, segurança de produção, integração com Google ou WhatsApp.

### Cinco frentes

1. **Segurança e isolamento:** controles de clínica, HMAC para enquetes, idempotência, pausa auditável e grants *fictícios* de operador, não login real.
2. **Atendimento/agenda:** horários apenas de vistas autorizadas e recentes fornecidas por simulação, enquetes por clique e confirmação separada; sem criar evento Google real.
3. **Integrações/implantação:** demonstrador WSGI sem dados reais; Google OAuth, Meta WhatsApp e hospedagem ainda precisam de autorização, credenciais e validação externa.
4. **Cobrança:** assinatura por **clínica**, franquia de **pacientes únicos atendidos** e excedentes; custos por mensagem são internos e alimentam simulação de margem, sem alterar a unidade cobrada do cliente.
5. **Captação comercial:** qualificação e consentimento empresarial, sem mensagens ou propostas reais emitidas automaticamente.

O **briefing mostrado ao profissional** deve conter somente três informações: motivo da consulta; se é primeira consulta ou retorno; se possui exames e quais. Cadastro, observações e histórico ficam separados.

### Testes offline

```bash
cd nexus_integrado
python scripts/run_test_shards.py
```

### Demonstrador web estritamente fictício

Build previsto: `pip install -r nexus_integrado/requirements-hosted-demo.txt`.

Start previsto: `gunicorn --chdir nexus_integrado hosted_demo:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30 --limit-request-line 2048 --limit-request-field_size 4096`.

**Não publicar outros servidores do repositório, não configurar dados de pacientes, não expor segredos e não usar recursos pagos sem autorização.** A implantação precisa de acesso do Render ao repositório privado e revisão. Não tornar o repositório público.

### Condição para piloto real

Os [nove gates de produção](nexus_integrado/docs/CHECKLIST_PUBLICACAO_2026-10-21.md) permanecem sem evidências externas verificadas (0/9). Exigem autenticação real, OAuth Google por clínica, Meta WhatsApp oficial, persistência, backup/restauração, LGPD, monitoramento e piloto completo em ambiente separado.

**Revisão:** PR de consolidação em rascunho, sem merge automático em `main`. Não houve atendimento de pacientes reais, envio, faturamento nem alteração no projeto NÁUTILOS.
