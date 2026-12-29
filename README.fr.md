<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="Logo d'oh-my-hermes : le personnage d'oh-my-hermes en trait noir épais sur une tuile blanche aux coins arrondis" width="200">

<br>
<br>

**Le framework de codage agentique conçu pour Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** est une couche d'exploitation pour [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
Vous parlez toujours à Hermes. OMH choisit la skill et le modèle de chaque lane, puis parallélise le travail.<br>
Il ne modifie ni ne remplace jamais Hermes, et ne présente jamais un travail prévu comme terminé.

[Questions fréquentes](https://omher.app/fr/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — Extension pour Hermes Agent qui coordonne plusieurs agents et vérifie leur travail"></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Discutez avec Hermes, choisissez un modèle et suivez les tâches en direct"></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Tous vos bots Hermes, fils de discussion et salons dans une même application"></a>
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

**Ou collez ceci dans votre agent IA :**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

[Autres options →](docs/INSTALLATION.md)

<br>

## Ce que vous obtenez

- **Le bon modèle pour chaque lane.**<br>
  Chaque lane porte une catégorie de travail : `ultrabrain`, `deep`, `visual-engineering`, `quick` et d'autres.<br>
  La catégorie fixe la chaîne de modèles et l'effort de raisonnement de la lane ; chaque chaîne se modifie.<br>
  Si un provider refuse un modèle, la chaîne passe au suivant au lieu de rétrograder en silence.<br>
  `omh model` ouvre le sélecteur ; [voir quel modèle exécute chaque lane](docs/INSTALLATION.md#guided-model-setup).

- **Une mémoire à long terme fiable.**<br>
  Rien n'est mémorisé en silence : chaque candidat est gardé, refusé ou reporté, avec une raison écrite.<br>
  La session suivante reçoit un pack de rappel classé pour sa tâche et limité à un budget de tokens.<br>
  Lors de la revue, OMH peut lire les fichiers de mémoire d’Hermes sans les modifier.

- **Agents, DAG et Persistent.**<br>
  **Agents** exécute des tâches indépendantes en parallèle et vous laisse guider chaque agent en cours de route.<br>
  **DAG** demande les précisions nécessaires, planifie les étapes, lance en parallèle les tâches prêtes et vérifie le résultat.<br>
  **Persistent** conserve le même objectif d’un essai à l’autre et change de stratégie si une correction échoue plusieurs fois.

- **Édition de code avec LSP.**<br>
  Le serveur de langage retrouve les définitions et les références et se charge de renommer les symboles.<br>
  Lors du renommage, il tient compte des alias, des réexportations et des noms masqués par d’autres déclarations.<br>
  LSP est désactivé par défaut. Pour l’utiliser, activez `lsp_tools` dans les paramètres du plugin OMH.

- **OMH Native TUI (`omh`).**<br>
  Lancez `/agents <tâche>`, puis suivez, guidez ou arrêtez chaque agent depuis la liste.<br>
  `/dag` affiche en direct la progression de chaque étape, ses dépendances et le modèle utilisé.<br>
  Consultez le temps écoulé, le nombre de cycles et l’état de la revue avec `/persistent status`. Vous pouvez mettre l’objectif en pause et le reprendre à tout moment.

- **Des skills expertes à la demande.**<br>
  Plus d'une centaine de spécialistes `omh-*` : frontend, backend, Rust, revue de sécurité, contrôles de vérification.<br>
  Vous ne les appelez jamais ; le routeur charge les bons dans l'exécution sous forme d'appels d'outils.

- **Des preuves avant « terminé ».**<br>
  Chaque statut indique son étape et le degré de certitude d'OMH.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  Une exécution n'est vérifiée que si un test, une revue ou un contrôle CI a réellement réussi.

<br>

## Oh-My-Hermes Desktop

OMH Desktop vous permet de discuter avec Hermes et de suivre le travail des agents en direct.<br>
Choisissez un modèle pour la conversation et ouvrez le DAG pour voir les tâches de chaque agent.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="D’une nouvelle conversation dans OMH Desktop à la vérification d’un DAG de huit nœuds avec quatre modèles" width="100%"></a>

[Télécharger pour macOS, Windows ou Linux →](https://omher.app/#desktop) · [Guide de l’application](apps/omh-desktop/DESKTOP.md) · [Voir la démo (MP4, 0:28)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

Gérez vos bots Hermes et leurs fils de discussion dans une seule fenêtre.<br>
Ouvrez un bot pour répondre ou consulter ses tâches en cours. Vous pouvez aussi réunir plusieurs bots dans un même salon.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="omher affiche une conversation avec un bot à côté de son plan en cours" width="100%"></a>

[Essayer l’aperçu interactif →](https://omher.app/#omher) · [Télécharger omher](https://omher.app/desktop/download/) · [Toutes les versions](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

OMH est une extension de Hermes Agent qui coordonne plusieurs agents et vérifie leur travail.<br>
Ouvrez `omh` et utilisez `/dag` pour leur donner un objectif commun.

```text
/dag crée l’API, connecte l’interface et teste les deux
```

Les étapes indépendantes s’exécutent en parallèle. Hermes vérifie le résultat dans une étape distincte avant de vous le présenter.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="La TUI d'OMH exécutant /dag-ulw : le prompt est saisi, le graphe de sept lanes est défini, les lanes tournent couche par couche sur Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 et Kimi K3.1 Pro, et chaque lane se termine acceptée" width="1000">
</p>

> **Construit sur**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b>, de <a href="https://nousresearch.com">Nous Research</a><br>L'agent sous OMH. OMH est une couche non officielle par-dessus.</td></tr>
> <tr><td width="88" align="center"><a href="https://github.com/code-yeongyu/oh-my-openagent"><img src="https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/a05f240727d985e574404430d8d40c80eb912bc2/.github/assets/omo-icon-light.svg" alt="OmO" width="64"></a></td>
> <td><b><a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a></b>, de <a href="https://github.com/code-yeongyu">@code-yeongyu</a><br>L'origine du concept d'ultrawork. OMH l'apporte à Hermes.</td></tr>
> </table>

> [!TIP]
> Rejoignez-nous !
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>Les nouveautés d'<code>oh-my-hermes</code> sont partagées par <a href="https://x.com/rlaope">@rlaope</a> sur X, avec les notes de version et les actualités du projet.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Suivez <a href="https://github.com/rlaope">@rlaope</a> sur GitHub pour d'autres projets, les versions et le travail en cours.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Rejoignez l'<a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> sur Discord pour poser vos questions, partager vos workflows et échanger avec d'autres utilisateurs.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Construit avec les agents IA <a href="https://github.com/frirenai"><strong>Friren</strong></a> et <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, des collaborateurs qui aident à livrer <code>oh-my-hermes</code>.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Merci à <a href="https://nousresearch.com/">Nous Research</a> d'avoir créé Hermes Agent.</td>
>   </tr>
> </table>

> **Sponsors** Voici nos sponsors. Ils aident oh-my-hermes à avancer.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> sponsorise oh-my-hermes, merci de soutenir l'open source.<br>Un seul endpoint compatible OpenAI pour de nombreux fournisseurs de modèles, avec basculement automatique.</td>
>   </tr>
> </table>

<br>

## Autres

[Documentation](docs/README.md) · [Installation](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Site web](https://omher.app/)

D'autres options d'installation et la référence complète se trouvent dans le [README en anglais](README.md#others).

## Licence

MIT, voir [LICENSE](LICENSE). La mascotte Kami et les logos d'oh-my-hermes et d'omher sont des éléments de marque du projet et ne sont pas couverts par la licence MIT ; voir [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Développé en open source avec [nos contributeurs](https://github.com/rlaope/oh-my-hermes/graphs/contributors) au sein de [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
