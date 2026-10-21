# Assistente NEXUS — Revalidação conservadora ao reativar a clínica

**Entrega de 20/10/2026 — simulação local, dados 100% fictícios.**

## Por que existe

Até a versão de 1.147 testes, o comando administrativo `safety_resume` validava a integridade local, mas não obrigava uma nova conferência do Google Agenda. Uma clínica suspensa por indisponibilidade poderia, portanto, voltar a operar sem demonstrar que todos os calendários estavam acessíveis e atualizados.

## Contrato implementado

- A integração `make_scheduling_refresh(scopes, reader)` agora produz `GoogleReadOnlyRefresh`, um objeto tipado. O `SchedulingService` registra no SQLite, **por clínica**, a exigência permanente de revalidação para o comando `safety_resume`. O registro sobrevive à reinicialização. Não há comando de desativação pela API.
- Ao retomar uma clínica previamente vinculada ao Google, é obrigatória aprovação explícita de um `clinic_admin`, seguida de nova rodada de leitura de **todos** os calendários configurados e verificação de integridade local. Um callback genérico, token ausente, conexão indisponível, escopo incorreto, evento conflitante, calendário parcial ou snapshot vencido mantém o bloqueio.
- A fotografia precisa ter `fetched_at` **igual ou posterior** ao registro da pausa; uma cópia feita antes do incidente não serve, ainda que sua idade seja de poucos segundos. O leitor é chamado novamente ao retomar; é responsabilidade do provedor real não reutilizar respostas antigas sob carimbos falsos.
- A leitura e a decisão local de reativar ocorrem sob uma mesma transação SQLite. Caso alguma verificação falhe, o sistema mantém a pausa e o ticket de incidente em aberto, sem confirmar agendamento, sem enviar WhatsApp e sem gravar no Google.
- A integração preserva bloqueios externos não provenientes do Google. Também detecta marcadores `google:` persistidos por versões antigas: se existirem, impedem reativação sem integração tipada, mesmo se a tabela nova de política ainda não existir.
- Uma clínica que **nunca** foi vinculada ao Google e está em modo exclusivamente offline conserva o fluxo de reativação local anterior. Para migração de bancos antigos cujo calendário sincronizava *zero eventos*, é obrigatório inicializar o serviço com o objeto tipado antes de expor a rota de retomada.
- `safety_status` inclui `calendar_revalidation_required`. Em retorno de `safety_resume`, informa o mesmo sinal de proteção, sem dados de pacientes.

## Uso fictício

```python
from nexus_adaptacao.google_gate import CalendarScope, make_scheduling_refresh
from nexus_adaptacao.scheduling_service import SchedulingService

scopes = [CalendarScope('nexus-testes@group.calendar.google.com', 'medico-1', 'unidade-1')]
refresh = make_scheduling_refresh(scopes, reader_ficticio)
service = SchedulingService('clinica-simulada.sqlite', refresh)
service.execute(admin, 'safety_pause', {'reason': 'calendar_unavailable'}, now=agora)
# Releitura validada ou erro OperationsPaused. NENHUM envio externo.
service.execute(admin, 'safety_resume', {'review_acknowledged': True}, now=agora)
```

`reader_ficticio` deve produzir `GoogleBusySnapshot` completo; **não** significa credencial Google autorizada. A integração de OAuth real depende de configuração externa, consentimento e tratamento de eventos espelhados.

## Verificação

Foram adicionados `tests/test_calendar_resume.py` com **22 testes** de persistência, migração parcial, revalidação após pausa, leitura velha, falha no segundo calendário, autorização, colisões, concorrência e auditoria. **Total: 1.169 aprovados** (231 históricos + 938 atuais), executados no mesmo pacote por conjuntos para respeitar o limite do ambiente.

```bash
python run_tests_partitioned.py
# ou, sem restrição de tempo do ambiente:
python run_tests.py
```

## Ainda NÃO é implantação

- Falta integrar OAuth Google real, autenticação forte de produção, credenciais por clínica, leitura real e autorização explícita para escrever; o uso atual continua offline.
- A revalidação **não** é lock distribuído. O SQLite não impede que workers externos executem ações já iniciadas. Antes de atender pacientes reais: fencing, reconciliação de operações, mecanismo de rechecagem pré-escrita e recuperação comprovada.
- Fazer I/O de rede dentro da transação local pode causar espera e disputas de bloqueio. Redesenhar com protocolo de leitura fora da transação e comparação de versão antes de escalar.
- Falta lidar com tokens expirados, quotas do provedor, calendário alterado após a leitura, políticas LGPD, retenção, segregação de acesso, auditoria fora do banco, backups e monitoramento.
- O leitor de OAuth legado usa `fetched_at=now` para o instante solicitado; uma integração real deve demonstrar que esse carimbo corresponde à leitura efetiva, sem cache indevido.
- Persistem `ResourceWarning` de conexões SQLite em alguns testes legados. **Esses avisos não foram classificados como testes reprovados**, mas permanecem dívida técnica.
- Não foi enviado WhatsApp nem alterado Google Agenda real. O projeto NÁUTILOS não foi modificado.
