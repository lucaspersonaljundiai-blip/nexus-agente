# NEO Android — protótipo de comandos (0.1.0)

Aplicativo **independente**, criado em ramificação de experimento. Não altera o NEXUS da branch main.

## O que realmente faz
- Recebe comandos digitados em português;
- Abre Calculadora, Configurações e navegador com intenções Android;
- Disponibiliza serviço de acessibilidade opt-in para tocar em um botão/texto visível por comando explícito;
- Permite interromper solicitações futuras, limpar comando e não guarda conteúdo capturado.

## O que NÃO faz nesta versão
- Ainda **não contém Liquid LFM2.5** nem um runtime GGUF; parser de comandos é baseado em regras;
- Não reconhece voz, não controla outros aplicativos de forma autônoma e não confirma sucesso externo;
- Não pode instalar-se ou habilitar acessibilidade sem interação do proprietário do aparelho.

## Compilação
Requer JDK 17, Android SDK 35 e Gradle 8.9:
```sh
gradle -p neo-android :app:assembleDebug
```
APK em `neo-android/app/build/outputs/apk/debug/app-debug.apk` quando compilado. O workflow de GitHub Actions publica APK como artefato caso esteja habilitado.

## Segurança
Sem permissão de internet, sem envio de dados e sem ações automáticas em segundo plano.
Controle de acessibilidade é facultativo e precisa ser habilitado/desabilitado no próprio aparelho.
Somente use o protótipo para testes. NÃO publique em loja ou distribua como produto pronto.

## Próximas etapas
1. Validar abertura de Calculadora no Android 16.
2. Integrar runtime GGUF compatível com LFM2.5 1.2B Q4_K_M de fonte oficial; testar memória e latência em 6 GB.
3. Implementar confirmação de resultados com leitura acessível, circuito de aprovação e testes instrumentados.
