# Progresso técnico — Assistente NEXUS

**Data da entrega:** 20/10/2026

## Escopo aprovado

Assistente NEXUS para Clínicas de Atendimento Especializado: serve profissionais e clínicas com agenda, não somente consultórios odontológicos. Regra central: o NEXUS deve trabalhar de forma discreta e confiável, sem interromper o profissional por decisões rotineiras.

## Evidências

- **52 testes novos e independentes executados e aprovados** no módulo `nexus_adaptacao`.
- Testes demonstram validação de serviços em medicina, odontologia, fisioterapia, psicologia, nutrição e situações de estética que exigem aprovação.
- Uma demonstração offline identifica vaga ocupada e oferece simultaneamente as demais opções disponíveis.
- Nenhum evento foi gravado, alterado ou excluído no Google Agenda, nem mensagem real enviada.

## Limitação real

O ZIP histórico `nexus_dentario_v09_google_somente_leitura.zip` está listado na Biblioteca `/Projeto Nexus`, mas a tentativa de extrair seus bytes falhou com erro de autorização do arquivo do Projeto. Por isso **não** foi possível editar diretamente a aplicação v0.9, executar a suíte histórica nem comprovar compatibilidade. Os números 231 e 256 são informações de execuções anteriores, não revalidadas nesta entrega. Este módulo não é implantação em produção.

## Itens prontos para futura integração

- Regras de especialidades parametrizadas.
- Restrições de profissional, local, recurso, primeira visita, intervalo e antecedência.
- Controle de contato autorizado e de serviços que exigem aprovação da equipe.
- Filtro de conflitos e cancelamentos pendentes.
- Ofertas com todas as opções elegíveis na mesma mensagem.
- Cuidado com conflitos de fusos, duplicidade e horários expirados.

## Próxima dependência

Disponibilizar uma cópia acessível do ZIP 0.9 como anexo nesta conversa para compatibilizar o módulo com o motor já existente e reexecutar todos os testes anteriores. A integração com escrita no Google Agenda permanece bloqueada até aprovação explícita para testes fictícios.
