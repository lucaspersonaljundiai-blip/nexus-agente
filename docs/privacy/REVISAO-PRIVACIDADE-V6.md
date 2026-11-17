# Proposta de política do piloto V6 — aprovação pendente

Identificação e contato fornecidos diretamente pelo usuário:
Lucas Felipe Sanguino; nexusia69@gmail.com. Nenhum CNPJ ou contato de conta
conectada foi inferido. A proposta em `privacidade-v6.html` já incorpora esses
dados e não contém campos em branco. Não foi publicada como política vigente.

Decisões propostas para aprovação do responsável:

- Limitar o aviso ao piloto voluntário com agenda fictícia, sem diagnóstico ou
  atendimento clínico. Não habilitar os outros 29 áudios nem transcrição.
- Solicitar autorização informada e específica antes da próxima execução,
  registrando as finalidades e integrações autorizadas. Uma escolha de horário
  ou autorização OAuth, isoladamente, não é consentimento para toda finalidade.
- Explicar o tratamento por Meta, Google e Render e a hospedagem de execução em
  Virginia. O responsável deve validar o mecanismo aplicável às transferências;
  o texto não afirma que a plataforma já oferece conformidade automática.
- Conservar os dados de cada teste até encerrar a execução e conferir seus
  resultados; em seguida, revisar manualmente a necessidade de conservação e
  eliminar ou anonimizar o que não for mais necessário. Documentar qualquer
  preservação mínima para incidentes, solicitações, obrigações ou direitos.
  Não existe promessa de exclusão automática ou de prazo técnico não adotado.
- Receber pedidos de privacidade no contato confirmado, verificar a identidade
  de forma proporcional e encaminhar o atendimento aos provedores quando
  necessário. A rotina é de responsabilidade humana, não um endpoint automático.

Publicar a política pressupõe que o responsável aprove e adote esses
procedimentos. A página descreve a proposta de operação futura do piloto; não
valida retroativamente consentimentos, descartes ou transferências anteriores.
Não há afirmação de conformidade jurídica integral ou de aprovação pela ANPD.

## Publicação preparada, ainda desativada

Rota planejada: `https://nexus-v6-standby-teste.onrender.com/privacidade`.
O arquivo estático pode ser servido pelo serviço gratuito já existente apenas
com `NEXUS_V6_PUBLIC_PRIVACY_APPROVED=YES`, no serviço/host HTTPS exatos.
A rota não acessa credenciais, banco, cliques, Google ou envio Meta. Permite
somente GET/HEAD; o padrão é 404. A flag deve permanecer ausente antes da
aprovação explícita de publicação. O endereço ainda não é uma página pública
validada e não deve ser cadastrado antecipadamente na Meta.

Após aprovação: implantar esta branch no serviço público, habilitar somente a
flag da página, verificar GET/HEAD e acesso externo sem login e preencher a URL
da política na Meta. Não habilitar cliques, START, mídia ou CREATE. A publicação
do app e qualquer aceitação de termos exigem revisão da etapa efetivamente
apresentada pela Meta; a aprovação da página não equivale a aceitar novos termos.

Fontes públicas consultadas em 17/11/2026:

- https://www.gov.br/anpd/pt-br/assuntos/titular-de-dados/direito-dos-titulares
- https://www.gov.br/anpd/pt-br/acesso-a-informacao/perguntas-frequentes

Validação local: 154 testes V6 passaram, incluindo cinco testes da nova rota
estática (padrão desligado, host/HTTPS/serviço, dados públicos confirmados,
ausência de vazamento de ambiente/query, GET/HEAD, métodos e arquivo inválido).
Não houve publicação da página, alteração na Meta ou reativação do piloto.
