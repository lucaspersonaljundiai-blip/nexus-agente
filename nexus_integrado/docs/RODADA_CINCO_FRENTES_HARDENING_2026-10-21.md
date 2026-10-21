# NEXUS — rodada 2 de reforço nas cinco frentes (21/10/2026)

Estado: protótipo offline, sem acesso a pacientes reais. A branch de revisão segue sem merge e sem deploy. Este trabalho é incremental à rodada de 1.579 testes do PR #9, e não altera o NÁUTILOS.

## Alterações por frente

1. **Segurança:** seleção selada passa a versão interna 2 e carrega instante de emissão e instante do snapshot original na assinatura. A revalidação recusa reutilização do mesmo snapshot e qualquer fotografia lida até o momento da seleção. A foto fornecida pelo chamador ainda NÃO prova acesso ao Google nem escrita real. Tokens v1 gerados no protótipo anterior são rejeitados; não há sessão de paciente de produção a migrar.
2. **Atendimento/agendas:** enquetes de dias e vagas aceitam paginação. O resultado expõe como selecionáveis exclusivamente os IDs da página visível; navegar não confirma nada. A confirmação segue exigindo nova leitura e transação separada após escolha explícita.
3. **Integrações:** testes negativos verificam que a demonstração nunca considera a alegação de origem Google como OAuth verificado, e que os caminhos de estado continuam só de leitura. Render ainda exige autorização do repositório privado antes de hospedar o demonstrador isolado.
4. **Cobrança:** orçamento fictício adulterado com receita não numérica, NaN/infinito/negativa ou marcadores contraditórios de risco e revisão é rejeitado antes de exibir uma proposta. O módulo `tier_stress_recommendation.py` compara planos por clínica em volume normal e pico de mensagens, bloqueia recomendações inviáveis e jamais altera contratos. Projeções continuam hipótese; preços/recebíveis reais inexistem.
5. **Captação:** proposta do programa Parceiro Fundador bloqueada para clínicas com estágio comercial finalizado como desqualificado ou contratado, mesmo se flags antigas autorizassem contato.

## Regressão

Novos arquivos `tests/test_five_fronts_hardening.py` com 18 testes e `tests/test_tier_stress_recommendation.py` com 10 testes, além dos 1.579 testes anteriores. A aprovação somente será declarada mediante evidência do GitHub Actions no commit com essas mudanças. Comando direcionado: `cd nexus_integrado && python -m unittest discover -s tests -p test_five_fronts_hardening.py -v`.

## Restrições antes de produção

A exigência de snapshot pós-clique não é equivalente a reconsultar o Google: o verdadeiro conector deverá obter um novo snapshot diretamente do provedor, após o primeiro clique, revalidar disponibilidade e escrever sob autorização/reconciliação. Google OAuth, WhatsApp Meta, hospedagem, autenticação de operador, backups restauráveis, LGPD e nove gates de produção seguem pendentes. Não usar token offline v2 para agendar pacientes reais.

Nenhuma cobrança, disparo, criação de consulta ou serviço pago foi realizada por esta rodada.

**Nota de regressão:** uma primeira execução de CI detectou hipótese incorreta em teste de ordenação de IDs de vagas com horários iguais (`slot10` ordena antes de `slot2` em ordem textual); o teste foi ajustado para a ordenação realmente contratada, sem alterar comportamento funcional. Não marcar a rodada como aprovada antes do CI final.
