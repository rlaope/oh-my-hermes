<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="Logo di oh-my-hermes: il personaggio di oh-my-hermes a tratto nero spesso su una tessera bianca con angoli arrotondati" width="200">

<br>
<br>

**Il framework di coding agentico creato per Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** è un livello operativo per [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
Continui a parlare con Hermes. OMH sceglie la skill e un modello per ogni lane, ed esegue il lavoro in parallelo.<br>
Non modifica né sostituisce mai Hermes, e non presenta mai come fatto un lavoro solo pianificato.

[Domande frequenti](https://omher.app/it/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — Plugin di Hermes Agent per coordinare più agenti e verificarne il lavoro"></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Chatta con Hermes, scegli il modello e segui le attività in tempo reale"></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Bot Hermes, conversazioni e stanze condivise in una sola app"></a>
</p>

<br>

## Installazione

```sh
curl -fsSL https://omher.app/install | sh
omh setup
```

**Windows (PowerShell 5.1+):**

```powershell
irm https://omher.app/install.ps1 | iex
omh setup
```

**Oppure incolla questo nel tuo agente IA:**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

[Altre opzioni →](docs/INSTALLATION.md)

<br>

## Cosa ottieni

- **Il modello giusto per ogni lane.**<br>
  Ogni lane ha una categoria di lavoro: `ultrabrain`, `deep`, `visual-engineering`, `quick` e altre.<br>
  La categoria sceglie la catena di modelli e lo sforzo di ragionamento della lane; ogni catena è modificabile.<br>
  Se un provider rifiuta un modello, la catena passa al successivo invece di declassare in silenzio.<br>
  `omh model` apre il selettore; [guarda quale modello esegue ogni lane](docs/INSTALLATION.md#guided-model-setup).

- **Memoria a lungo termine di cui fidarti.**<br>
  Niente viene ricordato in silenzio: ogni candidato è tenuto, rifiutato o rinviato con un motivo scritto.<br>
  La sessione successiva riceve ricordi ordinati per il suo compito, entro un budget di token.<br>
  Durante la revisione, OMH può leggere i file di memoria di Hermes senza modificarli.

- **Agents, DAG e Persistent.**<br>
  **Agents** esegue attività indipendenti in parallelo e ti permette di guidare ogni agente mentre lavora.<br>
  **DAG** chiede i dettagli mancanti, pianifica i passaggi, avvia in parallelo le attività pronte e verifica il risultato.<br>
  **Persistent** mantiene lo stesso obiettivo tra un tentativo e l’altro e cambia strategia se una correzione fallisce più volte.

- **Modifica del codice con LSP.**<br>
  Il server di linguaggio trova definizioni e riferimenti e si occupa di rinominare i simboli.<br>
  Quando rinomina un simbolo, tiene conto degli alias, delle riesportazioni e dei nomi nascosti da altre dichiarazioni.<br>
  LSP è disattivato per impostazione predefinita. Per usarlo, attiva `lsp_tools` nelle impostazioni del plugin OMH.

- **OMH Native TUI (`omh`).**<br>
  Inizia con `/agents <attività>`. Dall’elenco puoi seguire, guidare o fermare ciascun agente.<br>
  `/dag` mostra in tempo reale l’avanzamento di ogni passaggio, le sue dipendenze e il modello che usa.<br>
  Con `/persistent status` controlli il tempo trascorso, il numero di cicli e lo stato della revisione. Puoi sospendere e riprendere il lavoro sull’obiettivo quando vuoi.

- **Skill esperte su richiesta.**<br>
  Oltre cento specialisti `omh-*`: frontend, backend, Rust, security review, gate di verifica.<br>
  Non li chiami mai tu; il router carica quelli giusti nell'esecuzione come chiamate di tool.

- **Prove prima del “fatto”.**<br>
  Ogni stato indica la sua fase e quanto OMH ne è sicuro.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  Un'esecuzione conta come verificata solo quando un test, una review o un gate di CI è davvero passato.

<br>

## Oh-My-Hermes Desktop

Con OMH Desktop puoi chattare con Hermes e seguire il lavoro degli agenti in tempo reale.<br>
Scegli il modello per la conversazione e apri il DAG per vedere cosa fa ogni agente.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="Da una nuova chat in OMH Desktop alla verifica di un DAG con otto nodi e quattro modelli" width="100%"></a>

[Scarica per macOS, Windows o Linux →](https://omher.app/#desktop) · [Guida all’app desktop](apps/omh-desktop/DESKTOP.md) · [Guarda la demo (MP4, 0:40)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

Gestisci i bot di Hermes e i loro thread in un’unica finestra.<br>
Apri un bot per rispondere o controllare le attività in corso. Puoi anche riunire più bot nella stessa stanza.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="omher mostra la chat con un bot accanto al suo piano di lavoro in corso" width="100%"></a>

[Prova l’anteprima interattiva →](https://omher.app/#omher) · [Scarica omher](https://omher.app/desktop/download/) · [Tutte le versioni](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

OMH è un plugin di Hermes Agent che coordina più agenti e ne verifica il lavoro.<br>
Apri `omh` e usa `/dag` per assegnare loro un obiettivo comune.

```text
/dag crea l’API, collega l’interfaccia e verifica entrambe
```

I passaggi indipendenti vengono eseguiti in parallelo. Hermes verifica il risultato in una fase separata prima di comunicartelo.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="La TUI di OMH che esegue /dag-ulw: il prompt viene digitato, il grafo a riquadri di sette lane viene definito, le lane girano strato per strato su Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 e Kimi K3.1 Pro, e ogni lane termina accettata" width="1000">
</p>

> **Costruito su**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b> di <a href="https://nousresearch.com">Nous Research</a><br>L'agente su cui gira OMH. OMH è un livello indipendente non ufficiale.</td></tr>
> <tr><td width="88" align="center"><a href="https://github.com/code-yeongyu/oh-my-openagent"><img src="https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/a05f240727d985e574404430d8d40c80eb912bc2/.github/assets/omo-icon-light.svg" alt="OmO" width="64"></a></td>
> <td><b><a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a></b> di <a href="https://github.com/code-yeongyu">@code-yeongyu</a><br>L'origine del concetto di ultrawork. OMH lo porta in Hermes.</td></tr>
> </table>

> [!TIP]
> Unisciti a noi!
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>Gli aggiornamenti di <code>oh-my-hermes</code> escono su <a href="https://x.com/rlaope">@rlaope</a> su X, insieme alle note di rilascio e alle novità del progetto.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Segui <a href="https://github.com/rlaope">@rlaope</a> su GitHub per altri progetti, rilasci e lavori in corso.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Entra nella <a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> su Discord per fare domande, condividere workflow e parlare con altri utenti.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Costruito con gli agenti IA <a href="https://github.com/frirenai"><strong>Friren</strong></a> e <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, collaboratori che aiutano a rilasciare <code>oh-my-hermes</code>.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Grazie a <a href="https://nousresearch.com/">Nous Research</a> per aver creato Hermes Agent.</td>
>   </tr>
> </table>

> **Sponsor** Questi sono i nostri sponsor. Aiutano oh-my-hermes ad andare avanti.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> sponsorizza oh-my-hermes, grazie per sostenere l'open source.<br>Un unico endpoint compatibile con OpenAI per molti provider di modelli, con failover automatico.</td>
>   </tr>
> </table>

<br>

## Altro

[Documentazione](docs/README.md) · [Installazione](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Sito web](https://omher.app/)

Altre opzioni di installazione e il riferimento completo sono nel [README in inglese](README.md#others).

## Licenza

MIT, vedi [LICENSE](LICENSE). La mascotte Kami e i loghi di oh-my-hermes e omher sono elementi del marchio del progetto e non sono coperti dalla licenza MIT; vedi [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Sviluppato in modo aperto con [i nostri contributori](https://github.com/rlaope/oh-my-hermes/graphs/contributors) come parte di [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
