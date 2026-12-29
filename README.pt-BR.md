<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="Logo do oh-my-hermes: o personagem do oh-my-hermes em traço preto grosso sobre um bloco branco de cantos arredondados" width="200">

<br>
<br>

**O framework de programação agêntica feito para o Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** é uma camada de operação para o [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
Você continua falando com o Hermes. O OMH escolhe skill e modelo por lane e roda o trabalho em paralelo.<br>
Ele nunca altera nem substitui o Hermes, e nunca relata trabalho planejado como concluído.

[Perguntas frequentes](https://omher.app/pt-br/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — Plugin do Hermes Agent que coordena vários agentes e verifica o trabalho deles"></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Converse com o Hermes, escolha o modelo e acompanhe as tarefas ao vivo"></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Bots do Hermes, conversas e salas compartilhadas em um só aplicativo"></a>
</p>

<br>

## Instalação

```sh
curl -fsSL https://omher.app/install | sh
omh setup
```

**Windows (PowerShell 5.1+):**

```powershell
irm https://omher.app/install.ps1 | iex
omh setup
```

**Ou cole isto no seu agente de IA:**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

[Mais opções →](docs/INSTALLATION.md)

<br>

## O que você ganha

- **O modelo certo para cada lane.**<br>
  Cada lane recebe uma categoria de trabalho: `ultrabrain`, `deep`, `visual-engineering`, `quick` e outras.<br>
  A categoria define a cadeia de modelos e o esforço de raciocínio da lane, e toda cadeia é editável.<br>
  Se um provider recusa um modelo, a cadeia passa ao próximo em vez de rebaixar em silêncio.<br>
  `omh model` abre o seletor; [veja qual modelo roda em cada lane](docs/INSTALLATION.md#guided-model-setup).

- **Memória de longo prazo confiável.**<br>
  Nada é lembrado em silêncio: cada candidato é mantido, recusado ou adiado com um motivo escrito.<br>
  A próxima sessão recebe lembranças ordenadas para a tarefa, dentro de um orçamento de tokens.<br>
  Durante a revisão, o OMH pode ler os arquivos de memória do Hermes sem alterá-los.

- **Agents, DAG e Persistent.**<br>
  **Agents** executa tarefas independentes em paralelo e permite que você oriente cada agente enquanto ele trabalha.<br>
  **DAG** pede os detalhes que faltam, planeja as etapas, executa em paralelo as tarefas que já podem começar e verifica o resultado.<br>
  **Persistent** mantém o mesmo objetivo entre tentativas e muda de estratégia quando uma correção falha várias vezes.

- **Edição de código com LSP.**<br>
  O servidor de linguagem localiza definições e referências e renomeia símbolos.<br>
  Ao renomear um símbolo, ele leva em conta aliases, reexportações e nomes ocultos por outras declarações.<br>
  O LSP vem desativado por padrão. Para usá-lo, ative `lsp_tools` nas configurações do plugin do OMH.

- **OMH Native TUI (`omh`).**<br>
  Comece com `/agents <tarefa>`. Na lista, você pode acompanhar, orientar ou interromper cada agente.<br>
  `/dag` mostra em tempo real o progresso de cada etapa, suas dependências e o modelo usado.<br>
  Consulte o tempo decorrido, o número de rodadas e o andamento da revisão com `/persistent status`. Você pode pausar e retomar o trabalho no objetivo quando quiser.

- **Skills especialistas sob demanda.**<br>
  Mais de cem especialistas `omh-*`: frontend, backend, Rust, revisão de segurança, gates de verificação.<br>
  Você nunca os chama; o router carrega os certos na execução como chamadas de ferramenta.

- **Evidência antes do “pronto”.**<br>
  Todo status mostra sua etapa e o quanto o OMH tem certeza dela.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  Uma execução só conta como verificada quando um teste, revisão ou gate de CI passou de fato.

<br>

## Oh-My-Hermes Desktop

Com o OMH Desktop, você conversa com o Hermes e acompanha o trabalho dos agentes em tempo real.<br>
Escolha o modelo da conversa e abra o DAG para ver a tarefa de cada agente.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="De uma nova conversa no OMH Desktop a um DAG verificado com oito nós e quatro modelos" width="100%"></a>

[Baixar para macOS, Windows ou Linux →](https://omher.app/#desktop) · [Guia do aplicativo](apps/omh-desktop/DESKTOP.md) · [Assistir à demonstração (MP4, 0:40)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

Gerencie seus bots do Hermes e as respectivas conversas em uma só janela.<br>
Abra um bot para responder ou conferir as tarefas em andamento. Você também pode reunir vários bots em uma mesma sala.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="O omher mostra a conversa com um bot ao lado do plano em andamento" width="100%"></a>

[Testar a prévia interativa →](https://omher.app/#omher) · [Baixar o omher](https://omher.app/desktop/download/) · [Todas as versões](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

O OMH é um plugin do Hermes Agent que coordena vários agentes e verifica o trabalho deles.<br>
Abra `omh` e use `/dag` para definir um objetivo comum.

```text
/dag crie a API, conecte a interface e teste as duas
```

As etapas independentes são executadas em paralelo. O Hermes verifica o resultado em uma etapa separada antes de apresentá-lo a você.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="A TUI do OMH rodando /dag-ulw: o prompt é digitado, o grafo de sete lanes é definido, as lanes rodam camada por camada em Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 e Kimi K3.1 Pro, e todas terminam aceitas" width="1000">
</p>

> **Construído sobre**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b>, da <a href="https://nousresearch.com">Nous Research</a><br>O agente sob o OMH. O OMH é uma camada não oficial por cima.</td></tr>
> <tr><td width="88" align="center"><a href="https://github.com/code-yeongyu/oh-my-openagent"><img src="https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/a05f240727d985e574404430d8d40c80eb912bc2/.github/assets/omo-icon-light.svg" alt="OmO" width="64"></a></td>
> <td><b><a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a></b>, de <a href="https://github.com/code-yeongyu">@code-yeongyu</a><br>A origem do conceito de ultrawork. O OMH o leva ao Hermes.</td></tr>
> </table>

> [!TIP]
> Venha com a gente!
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>As novidades do <code>oh-my-hermes</code> saem no <a href="https://x.com/rlaope">@rlaope</a> no X, junto com notas de versão e notícias do projeto.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Siga <a href="https://github.com/rlaope">@rlaope</a> no GitHub para ver mais projetos, versões e o trabalho em andamento.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Entre na <a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> no Discord para tirar dúvidas, compartilhar workflows e conversar com outros usuários.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Feito com os agentes de IA <a href="https://github.com/frirenai"><strong>Friren</strong></a> e <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, colaboradores que ajudam a entregar o <code>oh-my-hermes</code>.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Obrigado à <a href="https://nousresearch.com/">Nous Research</a> por criar o Hermes Agent.</td>
>   </tr>
> </table>

> **Patrocinadores** Estes são nossos patrocinadores. Eles ajudam o oh-my-hermes a seguir em frente.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> patrocina o oh-my-hermes, obrigado por apoiar o código aberto.<br>Um único endpoint compatível com OpenAI para muitos provedores de modelos, com failover automático.</td>
>   </tr>
> </table>

<br>

## Outros

[Documentação](docs/README.md) · [Instalação](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Site](https://omher.app/)

Mais opções de instalação e a referência completa estão no [README em inglês](README.md#others).

## Licença

MIT, veja [LICENSE](LICENSE). O mascote Kami e os logotipos do oh-my-hermes e do omher são ativos de marca do projeto e não são cobertos pela licença MIT; veja [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Feito em aberto com [nossos colaboradores](https://github.com/rlaope/oh-my-hermes/graphs/contributors) como parte do [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
