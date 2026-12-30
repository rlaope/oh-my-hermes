<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="oh-my-hermes-Logo: die oh-my-hermes-Figur in kräftiger schwarzer Linienzeichnung auf einer weißen Kachel mit abgerundeten Ecken" width="200">

<br>
<br>

**Das agentische Coding-Framework, entwickelt für Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** ist eine Betriebsschicht für [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
Du sprichst weiter mit Hermes. OMH wählt den Skill und ein Modell für jede Lane und arbeitet parallel.<br>
Es patcht oder ersetzt Hermes nie und meldet geplante Arbeit nie als erledigt.

[Häufige Fragen](https://omher.app/de/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — Hermes-Agent-Plugin zur Koordination mehrerer Agenten und Prüfung ihrer Ergebnisse"></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Mit Hermes chatten, Modelle wählen und Aufgaben live verfolgen"></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Hermes-Bots, Threads und gemeinsame Räume in einer App"></a>
</p>

<br>

## Installation

```sh
curl -fsSL https://omher.app/install | sh
omh setup
```

**Windows (PowerShell 5.1+):**

```powershell
irm https://omher.app/install.ps1 | iex
omh setup
```

**Oder füge das in deinen KI-Agenten ein:**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

[Weitere Optionen →](docs/INSTALLATION.md)

<br>

## Was du bekommst

- **Das passende Modell für jede Lane.**<br>
  Jede Lane trägt eine Arbeitskategorie: `ultrabrain`, `deep`, `visual-engineering`, `quick` und mehr.<br>
  Die Kategorie bestimmt Modellkette und Reasoning-Aufwand der Lane, und jede Kette ist editierbar.<br>
  Lehnt ein Provider ein Modell ab, geht die Kette zum nächsten weiter, statt still herabzustufen.<br>
  `omh model` öffnet die Auswahl; [sieh nach, welches Modell jede Lane ausführt](docs/INSTALLATION.md#guided-model-setup).

- **Langzeitgedächtnis, dem du vertrauen kannst.**<br>
  Nichts wird still gemerkt: Jeder Kandidat wird behalten, abgelehnt oder vertagt, mit schriftlichem Grund.<br>
  Die nächste Sitzung bekommt ein Recall-Paket, nach ihrer Aufgabe gerankt und auf ein Token-Budget gekürzt.<br>
  Bei der Prüfung kann OMH die Speicherdateien von Hermes lesen, ohne sie zu ändern.

- **Agents, DAG und Persistent.**<br>
  **Agents** führt unabhängige Aufgaben parallel aus und lässt dich jeden Agenten einzeln steuern.<br>
  **DAG** fragt bei Unklarheiten nach, plant die Schritte, führt startklare Aufgaben parallel aus und prüft das Ergebnis.<br>
  **Persistent** verfolgt bei jedem Versuch dasselbe Ziel und wechselt die Strategie, wenn eine Lösung wiederholt scheitert.

- **Code bearbeiten mit LSP.**<br>
  Der Sprachserver findet Definitionen und Verweise und benennt Symbole um.<br>
  Dabei berücksichtigt er Aliasse, Re-Exporte und gleichnamige Symbole in unterschiedlichen Gültigkeitsbereichen.<br>
  LSP ist standardmäßig deaktiviert. Du kannst `lsp_tools` in den Einstellungen des OMH-Plugins aktivieren.

- **OMH Native TUI (`omh`).**<br>
  Starte mit `/agents <Aufgabe>`. In der Liste kannst du einzelne Agenten beobachten, steuern oder stoppen.<br>
  `/dag` zeigt den Fortschritt jedes Schritts in Echtzeit, seine Abhängigkeiten und das verwendete Modell.<br>
  `/persistent status` zeigt die bisherige Laufzeit, die Anzahl der Runden und den Stand der Prüfung. Du kannst das Ziel pausieren und später wieder aufnehmen.

- **Experten-Skills auf Abruf.**<br>
  Über hundert `omh-*`-Spezialisten: Frontend, Backend, Rust, Security-Review, Verification-Gates.<br>
  Du rufst sie nie selbst auf; der Router lädt die passenden als Tool-Aufrufe in den Lauf.

- **Belege vor „fertig“.**<br>
  Jeder Status nennt seine Stufe und wie sicher sich OMH ist.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  Ein Lauf gilt nur dann als verifiziert, wenn ein Test, Review oder CI-Gate wirklich bestanden ist.

<br>

## Oh-My-Hermes Desktop

In OMH Desktop kannst du mit Hermes chatten und die Arbeit der Agenten live verfolgen.<br>
Wähle ein Modell für das Gespräch und öffne den DAG, um die Aufgaben der einzelnen Agenten zu sehen.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="Vom neuen Chat in OMH Desktop zum geprüften DAG mit acht Knoten und vier Modellen" width="100%"></a>

[Für macOS, Windows oder Linux herunterladen →](https://omher.app/#desktop) · [Desktop-Anleitung](apps/omh-desktop/DESKTOP.md) · [Demo ansehen (MP4, 0:40)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

Verwalte deine Hermes-Bots und ihre Nachrichten-Threads in einem Fenster.<br>
Öffne einen Bot, um zu antworten oder laufende Aufgaben zu prüfen. Du kannst auch mehrere Bots in einen gemeinsamen Raum einladen.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="omher mit einem Bot-Chat und dem aktuellen Arbeitsplan daneben" width="100%"></a>

[Live-Vorschau ausprobieren →](https://omher.app/#omher) · [omher herunterladen](https://omher.app/desktop/download/) · [Alle Versionen](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

OMH ist ein Plugin für Hermes Agent, das mehrere Agenten koordiniert und ihre Arbeit prüft.<br>
Öffne `omh` und beschreibe mit `/dag` das gemeinsame Ziel.

```text
/dag Erstelle die API, verbinde die Oberfläche und teste beides
```

Unabhängige Schritte laufen parallel. Bevor Hermes dir das Ergebnis meldet, wird es in einem eigenen Schritt geprüft.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="Die OMH-TUI führt /dag-ulw aus: Der Prompt wird getippt, der Box-Graph mit sieben Lanes wird definiert, die Lanes laufen Schicht für Schicht auf Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 und Kimi K3.1 Pro, und jede Lane endet als akzeptiert" width="1000">
</p>

> **Aufgebaut auf**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b> von <a href="https://nousresearch.com">Nous Research</a><br>Der Agent unter OMH. OMH ist eine inoffizielle Schicht darüber.</td></tr>
> <tr><td width="88" align="center"><a href="https://github.com/code-yeongyu/oh-my-openagent"><img src="https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/a05f240727d985e574404430d8d40c80eb912bc2/.github/assets/omo-icon-light.svg" alt="OmO" width="64"></a></td>
> <td><b><a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a></b> von <a href="https://github.com/code-yeongyu">@code-yeongyu</a><br>Der Ursprung des ultrawork-Konzepts. OMH bringt es zu Hermes.</td></tr>
> </table>

> [!TIP]
> Sei dabei!
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>Neuigkeiten zu <code>oh-my-hermes</code> teilt <a href="https://x.com/rlaope">@rlaope</a> auf X, zusammen mit Release Notes und Projekt-News.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Folge <a href="https://github.com/rlaope">@rlaope</a> auf GitHub für weitere Projekte, Releases und laufende Arbeit.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Tritt der <a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> auf Discord bei, um Fragen zu stellen, Workflows zu teilen und dich mit anderen auszutauschen.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Gebaut mit den KI-Agenten <a href="https://github.com/frirenai"><strong>Friren</strong></a> und <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, die als Mitwirkende <code>oh-my-hermes</code> mit ausliefern.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Danke an <a href="https://nousresearch.com/">Nous Research</a> für Hermes Agent.</td>
>   </tr>
> </table>

> **Sponsoren** Das sind unsere Sponsoren. Sie helfen, oh-my-hermes am Laufen zu halten.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> sponsert oh-my-hermes, danke für die Unterstützung von Open Source.<br>Ein OpenAI-kompatibler Endpoint für viele Modell-Provider, mit automatischem Failover.</td>
>   </tr>
> </table>

<br>

## Weiteres

[Doku](docs/README.md) · [Installation](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Website](https://omher.app/)

Weitere Installationsoptionen und die Referenz findest du im [englischen README](README.md#others).

## Lizenz

MIT, siehe [LICENSE](LICENSE). Das Kami-Maskottchen und die Logos von oh-my-hermes und omher sind Markenwerte des Projekts und fallen nicht unter die MIT-Lizenz; siehe [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Offen entwickelt mit [unseren Mitwirkenden](https://github.com/rlaope/oh-my-hermes/graphs/contributors) als Teil von [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
