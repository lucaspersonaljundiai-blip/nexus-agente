# Verificação de leitura da Agenda — preparação, não ativação

O código oferece uma consulta explícita, somente de leitura, com resposta mínima
(janela consultada e quantidade de intervalos ocupados). **Não demonstra vagas,
não agenda consultas, não cria eventos e não declara a clínica conectada.**
A preparação e os testes locais não autorizam implantação nem acesso real.

## Pré-requisitos externos ainda sujeitos a aprovação

- Implantação HTTPS e configuração de host/proxy revisadas; logs não podem
  registrar cookies, parâmetros OAuth, tokens, corpos ou parâmetros SQL sensíveis.
- Sessão autenticada atual, principal ativo e vínculo exato configurado entre
  operador, clínica, calendário e conta Google. Permissão de login/vinculação
  (`google_link_authorized`) **não** substitui autorização de leitura.
- Consentimento OAuth correspondente ao perfil de leitura + `openid`, identidade
  verificada e credencial válida no cofre cifrado. Um lock de reconciliação ou
  credencial próxima de expirar impede leitura; não há renovação automática.
- Política atual separada com `read_authorized` e `clinic_consented` explicitamente
  verdadeiros, `paused` e `revoked` falsos, validade vigente e vínculo autorizado
  de profissional, unidade e fuso. Não existem aprovação automática, linhas de
  política provisionadas por este código nem mutador administrativo público.
- Revisão e aplicação **separadamente autorizadas** de `SCHEMA_SQL` em
  `google_calendar_read_policy_pg.py`. O código não executa esse DDL. O runtime
  deve ter apenas SELECT na política, sem propriedade do schema/tabela, permissão
  de alterar políticas, reiniciar sequência ou desabilitar trigger. O administrador
  aprovado deve preservar a sequência crescente e o trigger de revisão em cada
  INSERT/UPDATE; exclusão/recriação também não pode reutilizar revisões.
- Chaves estáveis protegidas e independentes, conexões exclusivas novas por chamada,
  TLS e timeouts limitados. Não reutilizar uma transação/snapshot antigo nem
  substituir a política atual por cache ou dados enviados pelo navegador.

## Barreiras de execução

`build_calendar_reader` permanece fechado por padrão. Exige `enabled=True` e
`NEXUS_GOOGLE_CALENDAR_READ_ENABLED=1`, além das configurações validadas. Essas
barreiras **não concedem consentimento**. As rotas de integração existentes também
mantêm seus próprios requisitos de configuração; não alteramos configurações de
implantação para habilitar a funcionalidade.

A página `/operator/calendar` pode consultar `/operator/calendar/read-session`
para verificar sessão/política e obter CSRF; isso não abre o cofre nem consulta o
Google. Somente um clique explícito envia POST a `/operator/calendar/verify`.
Esse POST exige origem exata, sessão atual, CSRF e JSON limitado a 256 bytes com
apenas `period_start` e `period_end`: timestamps com fuso, janela máxima de 24h,
limitada às próximas 24h com tolerância de relógio de cinco minutos. Identificadores
de clínica/conta/calendário/profissional/unidade não são aceitos do navegador.

O leitor revalida sessão e política antes/depois de cada página do fornecedor e
descarta resultados quando detecta mudança. Isso **não é um lock transacional
sobre o Google**: revogação concorrente ainda pode ocorrer entre a verificação e
a requisição externa. Nenhum snapshot é uma autorização durável.

Falhas exigem revisão privada de sessão, política, credencial/configuração ou
serviço; a interface não repete a consulta automaticamente. Não exibe títulos,
identificadores de eventos, pacientes, tokens ou horários de atendimento livres.

## Limite das evidências locais

Os testes usam sessões, políticas, credenciais e páginas sintéticas; verificam
contratos WSGI/JavaScript e composição offline. Não comprovam SQL/ACL em PostgreSQL
real, permissões Google, custódia operacional, consentimento real, implantação ou
atendimento de pacientes. Nenhuma dessas ações foi executada por esta alteração.
