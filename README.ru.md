<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="Логотип oh-my-hermes: персонаж oh-my-hermes жирной чёрной линией на белой плитке со скруглёнными углами" width="200">

<br>
<br>

**Агентный фреймворк для программирования, созданный для Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** — операционный слой поверх [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
Вы общаетесь с Hermes. OMH выбирает навык и модель для каждой lane и ведёт работу параллельно.<br>
Он никогда не патчит и не заменяет Hermes и не выдаёт запланированную работу за сделанную.

[Частые вопросы](https://omher.app/ru/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — Плагин Hermes Agent для координации нескольких агентов и проверки их работы"></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Чат с Hermes, выбор модели и отслеживание задач в реальном времени"></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Боты Hermes, ветки обсуждений и общие комнаты в одном приложении"></a>
</p>

<br>

## Установка

```sh
curl -fsSL https://omher.app/install | sh
omh setup
```

**Windows (PowerShell 5.1+):**

```powershell
irm https://omher.app/install.ps1 | iex
omh setup
```

**Или вставьте это в своего ИИ-агента:**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

[Другие варианты →](docs/INSTALLATION.md)

<br>

## Что вы получаете

- **Подходящая модель для каждой lane.**<br>
  Каждой lane присваивается рабочая категория: `ultrabrain`, `deep`, `visual-engineering`, `quick` и другие.<br>
  Категория задаёт цепочку моделей и усилие рассуждения для lane; любую цепочку можно изменить.<br>
  Если provider отклоняет модель, цепочка переходит к следующей, а не понижает её молча.<br>
  `omh model` открывает выбор модели; [какая модель работает в каждой lane](docs/INSTALLATION.md#guided-model-setup).

- **Долговременная память, которой можно доверять.**<br>
  Ничего не запоминается молча: каждый кандидат принят, отклонён или отложен с записанной причиной.<br>
  Следующая сессия получает подборку памяти под свою задачу в пределах бюджета токенов.<br>
  При проверке памяти OMH может читать файлы памяти Hermes, не изменяя их.

- **Agents, DAG и Persistent.**<br>
  **Agents** запускает независимые задачи параллельно и позволяет управлять каждым агентом по ходу работы.<br>
  **DAG** уточняет недостающие детали, планирует шаги, запускает готовые задачи параллельно и проверяет результат.<br>
  **Persistent** сохраняет цель между попытками и меняет подход, если исправление снова и снова не срабатывает.

- **Работа с кодом через LSP.**<br>
  Языковой сервер находит определения и ссылки и переименовывает символы.<br>
  При переименовании он учитывает псевдонимы, реэкспорты и имена, перекрытые другими объявлениями.<br>
  По умолчанию LSP отключён. Чтобы использовать его, включите `lsp_tools` в настройках плагина OMH.

- **OMH Native TUI (`omh`).**<br>
  Запустите `/agents <задача>`. В списке можно следить за каждым агентом, давать ему указания или останавливать его.<br>
  `/dag` в реальном времени показывает ход выполнения каждого шага, его зависимости и используемую модель.<br>
  Команда `/persistent status` показывает, сколько времени прошло, сколько было раундов и как идёт проверка. Работу над целью можно приостановить и возобновить.

- **Экспертные навыки по запросу.**<br>
  Более сотни специалистов `omh-*`: фронтенд, бэкенд, Rust, ревью безопасности, гейты проверки.<br>
  Вызывать их не нужно: роутер сам подгружает нужные в прогон как вызовы инструментов.

- **Сначала доказательства, потом «готово».**<br>
  Каждый статус называет свой этап и степень уверенности OMH.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  Прогон считается проверенным, только если тест, ревью или гейт CI действительно прошли.

<br>

## Oh-My-Hermes Desktop

В OMH Desktop можно общаться с Hermes и следить за работой агентов в реальном времени.<br>
Выберите модель для беседы и откройте DAG, чтобы увидеть задачи каждого агента.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="От нового чата в OMH Desktop до проверки графа из восьми узлов с четырьмя моделями" width="100%"></a>

[Скачать для macOS, Windows или Linux →](https://omher.app/#desktop) · [Руководство по приложению](apps/omh-desktop/DESKTOP.md) · [Смотреть демо (MP4, 0:40)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

Управляйте ботами Hermes и их ветками обсуждений в одном окне.<br>
Выберите бота, чтобы ответить или проверить текущие задачи. Можно также собрать нескольких ботов в общей комнате.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="В omher рядом с чатом бота виден его текущий план работы" width="100%"></a>

[Открыть интерактивную демоверсию →](https://omher.app/#omher) · [Скачать omher](https://omher.app/desktop/download/) · [Все версии](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

OMH — плагин для Hermes Agent, который координирует нескольких агентов и проверяет их работу.<br>
Откройте `omh` и задайте общую цель с помощью `/dag`.

```text
/dag создай API, подключи интерфейс и протестируй оба компонента
```

Независимые шаги выполняются параллельно. Перед отправкой отчёта Hermes проверяет результат на отдельном этапе.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="OMH TUI выполняет /dag-ulw: вводится запрос, задаётся граф из семи lane, lane выполняются слой за слоем на Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 и Kimi K3.1 Pro, и каждая lane завершается со статусом accepted" width="1000">
</p>

> **Основа**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b> от <a href="https://nousresearch.com">Nous Research</a><br>Агент под OMH. OMH — неофициальный слой поверх него.</td></tr>
> <tr><td width="88" align="center"><a href="https://github.com/code-yeongyu/oh-my-openagent"><img src="https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/a05f240727d985e574404430d8d40c80eb912bc2/.github/assets/omo-icon-light.svg" alt="OmO" width="64"></a></td>
> <td><b><a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a></b> от <a href="https://github.com/code-yeongyu">@code-yeongyu</a><br>Источник концепции ultrawork. OMH переносит её в Hermes.</td></tr>
> </table>

> [!TIP]
> Будьте с нами!
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>Новости <code>oh-my-hermes</code> публикуются в X у <a href="https://x.com/rlaope">@rlaope</a> вместе с заметками о релизах и новостями проекта.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Подписывайтесь на <a href="https://github.com/rlaope">@rlaope</a> в GitHub, чтобы следить за другими проектами, релизами и текущей работой.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Присоединяйтесь к <a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> в Discord: задавайте вопросы, делитесь workflow и общайтесь с другими пользователями.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Сделано вместе с AI-агентами <a href="https://github.com/frirenai"><strong>Friren</strong></a> и <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, которые помогают выпускать <code>oh-my-hermes</code>.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Спасибо <a href="https://nousresearch.com/">Nous Research</a> за создание Hermes Agent.</td>
>   </tr>
> </table>

> **Спонсоры** Это наши спонсоры. Благодаря им oh-my-hermes продолжает развиваться.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> спонсирует oh-my-hermes. Спасибо, что поддерживаете open source.<br>Один OpenAI-совместимый endpoint для множества провайдеров моделей с автоматическим failover.</td>
>   </tr>
> </table>

<br>

## Прочее

[Документация](docs/README.md) · [Установка](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Сайт](https://omher.app/)

Другие варианты установки и справочник есть в [английском README](README.md#others).

## Лицензия

MIT, см. [LICENSE](LICENSE). Талисман Kami и логотипы oh-my-hermes и omher — брендовые активы проекта и не охватываются лицензией MIT; см. [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Создаётся открыто вместе с [нашими контрибьюторами](https://github.com/rlaope/oh-my-hermes/graphs/contributors) в рамках [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
