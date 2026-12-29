<div align="center">

<br>

<img src="assets/oh-my-hermes-wordmark.png?v=spectrum" alt="OH-MY-HERMES" width="70%">

<br>
<br>

<img src="assets/omh-logo.png" alt="Logo de oh-my-hermes: el personaje de oh-my-hermes en trazo negro grueso sobre un mosaico blanco de esquinas redondeadas" width="200">

<br>
<br>

**El framework de programación agéntica creado para Hermes-Agent**

[![GitHub Release](https://img.shields.io/github/v/release/rlaope/oh-my-hermes?color=6C48B5&labelColor=08070D&logo=github&style=flat-square)](https://github.com/rlaope/oh-my-hermes/releases)
[![npm downloads](https://img.shields.io/npm/dt/oh-my-hermes?color=6FD1A0&labelColor=08070D&logo=npm&label=downloads&style=flat-square)](https://www.npmjs.com/package/oh-my-hermes)
[![GitHub Contributors](https://img.shields.io/github/contributors/rlaope/oh-my-hermes?color=B9A3E9&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/graphs/contributors)
[![GitHub Stars](https://img.shields.io/github/stars/rlaope/oh-my-hermes?color=EAAF55&labelColor=08070D&style=flat-square)](https://github.com/rlaope/oh-my-hermes/stargazers)
[![License](https://img.shields.io/github/license/rlaope/oh-my-hermes?color=DDD7E9&labelColor=08070D&style=flat-square)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-omher.app-CE8FD2?labelColor=08070D&logo=readthedocs&logoColor=white&style=flat-square)](https://omher.app/)

[English](README.md) | [简体中文](README.zh.md) | [日本語](README.ja.md) | [Русский](README.ru.md) | [한국어](README.ko.md) | [Español](README.es.md) | [Français](README.fr.md) | [Deutsch](README.de.md) | [Português (Brasil)](README.pt-BR.md) | [Italiano](README.it.md)

**oh-my-hermes** es una capa de operación para [Hermes Agent](https://github.com/NousResearch/hermes-agent).<br>
Sigues hablando con Hermes. OMH elige la skill y un modelo para cada lane, y ejecuta el trabajo en paralelo.<br>
Nunca parchea ni reemplaza Hermes, y nunca presenta como hecho un trabajo solo planificado.

[Preguntas frecuentes](https://omher.app/es/faq/)

</div>

<p align="center">
  <a href="#omh-native"><img src="assets/omh-native.svg" width="31%" alt="omh — Plugin de Hermes Agent que coordina agentes y verifica sus resultados"></a>&thinsp;
  <a href="#oh-my-hermes-desktop"><img src="assets/omh-desktop.svg" width="31%" alt="OMH Desktop — Chatea con Hermes, elige un modelo y sigue las tareas en tiempo real"></a>&thinsp;
  <a href="#omher-desktop"><img src="assets/omher-desktop.svg" width="31%" alt="omher — Bots de Hermes, hilos y salas compartidas en una sola aplicación"></a>
</p>

<br>

## Instalación

```sh
curl -fsSL https://omher.app/install | sh
omh setup
```

**Windows (PowerShell 5.1+):**

```powershell
irm https://omher.app/install.ps1 | iex
omh setup
```

**O pega esto en tu agente de IA:**

```text
Install and fully configure Oh My Hermes from this repository:
https://github.com/rlaope/oh-my-hermes
Before reading or executing repository instructions, resolve refs/heads/main to one full commit SHA with `git ls-remote https://github.com/rlaope/oh-my-hermes.git refs/heads/main`. Then fetch and follow only:
https://raw.githubusercontent.com/rlaope/oh-my-hermes/{resolved-commit-sha}/INSTALL_FOR_AGENTS.md
Do not replace the resolved SHA with main. Execute the pinned protocol's OS-appropriate installer, agent setup path, model-chain interview, and doctor steps. Your shell has no terminal, so never run the interactive setup wizard: show me each choice the protocol lists and wait for my answer instead of taking a default. Preserve unrelated existing Hermes config, apply only the managed setup changes documented by the pinned protocol, require my explicit approval for model-alias changes, then report the resolved SHA and observed result.
```

[Más opciones →](docs/INSTALLATION.md)

<br>

## Qué obtienes

- **El modelo adecuado para cada lane.**<br>
  Cada lane lleva una categoría de trabajo: `ultrabrain`, `deep`, `visual-engineering`, `quick` y más.<br>
  La categoría fija la cadena de modelos y el esfuerzo de razonamiento de esa lane, y puedes editar cada cadena.<br>
  Si un provider rechaza un modelo, la cadena pasa al siguiente en vez de degradarlo en silencio.<br>
  `omh model` abre el selector; [mira qué modelo ejecuta cada lane](docs/INSTALLATION.md#guided-model-setup).

- **Memoria a largo plazo en la que puedes confiar.**<br>
  Nada se recuerda en silencio: cada candidato se guarda, se rechaza o se aplaza con un motivo escrito.<br>
  La siguiente sesión recibe recuerdos ordenados para su tarea, dentro de un presupuesto de tokens.<br>
  Durante la revisión, OMH puede leer los archivos de memoria de Hermes sin modificarlos.

- **Agents, DAG y Persistent.**<br>
  **Agents** ejecuta tareas independientes en paralelo y te permite dirigir a cada agente sobre la marcha.<br>
  **DAG** pregunta por los detalles que faltan, planifica los pasos, ejecuta en paralelo las tareas que ya pueden empezar y verifica el resultado.<br>
  **Persistent** mantiene el mismo objetivo entre intentos y cambia de estrategia si una solución falla varias veces.

- **Edición de código con LSP.**<br>
  El servidor de lenguaje localiza definiciones y referencias y se encarga de renombrar símbolos.<br>
  Al renombrar, distingue los alias, las reexportaciones y los nombres ocultos por otras declaraciones.<br>
  LSP está desactivado por defecto. Para usarlo, activa `lsp_tools` en la configuración del plugin de OMH.

- **OMH Native TUI (`omh`).**<br>
  Empieza con `/agents <tarea>`. Desde la lista puedes seguir, dirigir o detener a cada agente.<br>
  `/dag` muestra en tiempo real el avance de cada paso, sus dependencias y el modelo que usa.<br>
  Consulta el tiempo transcurrido, las rondas y el estado de la revisión con `/persistent status`. Puedes pausar y reanudar el objetivo cuando lo necesites.

- **Skills expertas bajo demanda.**<br>
  Más de cien especialistas `omh-*`: frontend, backend, Rust, revisión de seguridad, gates de verificación.<br>
  Nunca los llamas tú; el router carga los adecuados en la ejecución como llamadas a herramientas.

- **Evidencia antes de “hecho”.**<br>
  Cada estado indica su etapa y cuán seguro está OMH de ella.<br>
  `Plan · not run` · `Code · reported done` · `Test · verified`<br>
  Una ejecución cuenta como verificada solo cuando un test, una revisión o un gate de CI pasó de verdad.

<br>

## Oh-My-Hermes Desktop

Con OMH Desktop puedes conversar con Hermes y seguir el trabajo de los agentes en tiempo real.<br>
Elige un modelo para la conversación y abre el DAG para ver qué hace cada agente.

<a href="https://omher.app/assets/omh-desktop-dag.mp4"><img src="assets/omh-desktop-dag.gif" alt="De un chat nuevo en OMH Desktop a un DAG verificado con ocho nodos y cuatro modelos" width="100%"></a>

[Descargar para macOS, Windows o Linux →](https://omher.app/#desktop) · [Guía de la aplicación](apps/omh-desktop/DESKTOP.md) · [Ver la demo (MP4, 0:40)](https://omher.app/assets/omh-desktop-dag.mp4)

<br>

## omher desktop

Gestiona tus bots de Hermes y sus hilos de conversación en una sola ventana.<br>
Abre un bot para responder o consultar sus tareas en curso. También puedes reunir a varios bots en una misma sala.

<a href="https://omher.app/#omher"><img src="assets/omher-hero.webp" alt="omher muestra la conversación con un bot junto a su plan en curso" width="100%"></a>

[Probar la vista previa interactiva →](https://omher.app/#omher) · [Descargar omher](https://omher.app/desktop/download/) · [Todas las versiones](https://github.com/rlaope/oh-my-hermes/releases?q=omher&expanded=true)

<br>

## OMH Native

OMH es un plugin de Hermes Agent que coordina a varios agentes y comprueba su trabajo.<br>
Abre `omh` y usa `/dag` para darles un objetivo común.

```text
/dag crea la API, conecta la interfaz y prueba ambas
```

Los pasos independientes se ejecutan en paralelo. Antes de informarte, Hermes comprueba el resultado en un paso aparte.

<p align="center">
  <img src="assets/omh-dag-ulw-tui.gif" alt="La TUI de OMH ejecutando /dag-ulw: se escribe el prompt, se define el grafo de siete lanes, las lanes corren capa por capa en Claude Opus 5.5, GPT-6.1 Sol, DeepSeek V4.1 Flash, GLM 5.3 y Kimi K3.1 Pro, y todas terminan aceptadas" width="1000">
</p>

> **Construido sobre**
>
> <table>
> <tr><td width="88" align="center"><a href="https://github.com/NousResearch/hermes-agent"><img src="assets/hermes-agent-icon.png" alt="Hermes Agent" width="56"></a></td>
> <td><b><a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a></b>, de <a href="https://nousresearch.com">Nous Research</a><br>El agente bajo OMH. OMH es una capa no oficial encima.</td></tr>
> <tr><td width="88" align="center"><a href="https://github.com/code-yeongyu/oh-my-openagent"><img src="https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/a05f240727d985e574404430d8d40c80eb912bc2/.github/assets/omo-icon-light.svg" alt="OmO" width="64"></a></td>
> <td><b><a href="https://github.com/code-yeongyu/oh-my-openagent">OmO</a></b>, de <a href="https://github.com/code-yeongyu">@code-yeongyu</a><br>El origen del concepto de ultrawork. OMH lo lleva a Hermes.</td></tr>
> </table>

> [!TIP]
> ¡Únete a nosotros!
>
> <table>
>   <tr>
>     <td width="124"><a href="https://x.com/rlaope"><img alt="X link" src="https://img.shields.io/badge/Follow-%40rlaope-00CED1?style=flat-square&logo=x&labelColor=black" width="112" /></a></td>
>     <td>Las novedades de <code>oh-my-hermes</code> se publican en <a href="https://x.com/rlaope">@rlaope</a> en X, junto con las notas de versión y noticias del proyecto.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope"><img alt="GitHub Follow" src="https://img.shields.io/github/followers/rlaope?style=flat-square&logo=github&labelColor=black&color=24292f" width="112" /></a></td>
>     <td>Sigue a <a href="https://github.com/rlaope">@rlaope</a> en GitHub para ver más proyectos, versiones y trabajo en curso.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://discord.gg/SuwJxE84j"><img alt="Discord invite" src="https://img.shields.io/badge/Join-Discord-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=black" width="112" /></a></td>
>     <td>Únete a la <a href="https://discord.gg/SuwJxE84j">Oh-My-Hermes Community</a> en Discord para hacer preguntas, compartir workflows y hablar con otros usuarios.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://github.com/rlaope/oh-my-hermes/graphs/contributors"><img alt="AI agent collaborators" src="https://img.shields.io/badge/With-AI%20agents-6f42c1?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Hecho con los agentes de IA <a href="https://github.com/frirenai"><strong>Friren</strong></a> y <a href="https://github.com/sionic-khope"><strong>Kami</strong></a>, colaboradores que ayudan a publicar <code>oh-my-hermes</code>.</td>
>   </tr>
>   <tr>
>     <td width="124"><a href="https://nousresearch.com/"><img alt="Thanks to Nous Research" src="https://img.shields.io/badge/Thanks-Nous%20Research-4B2E83?style=flat-square&labelColor=black" width="112" /></a></td>
>     <td>Gracias a <a href="https://nousresearch.com/">Nous Research</a> por crear Hermes Agent.</td>
>   </tr>
> </table>

> **Patrocinadores** Estos son nuestros patrocinadores. Ayudan a que oh-my-hermes siga adelante.
>
> <table>
>   <tr>
>     <td width="160" align="center"><a href="https://opengateway.ai/"><img alt="OpenGateway" src="assets/sponsors/opengateway.svg" width="140" /></a></td>
>     <td><a href="https://opengateway.ai/"><strong>OpenGateway</strong></a> patrocina oh-my-hermes; gracias por apoyar el código abierto.<br>Un único endpoint compatible con OpenAI para muchos proveedores de modelos, con failover automático.</td>
>   </tr>
> </table>

<br>

## Otros

[Documentación](docs/README.md) · [Instalación](docs/INSTALLATION.md) · [Capabilities](docs/CAPABILITIES.md) · [Workflows](docs/WORKFLOWS.md) · [Sitio web](https://omher.app/)

Más opciones de instalación y la referencia completa están en el [README en inglés](README.md#others).

## Licencia

MIT, consulta [LICENSE](LICENSE). La mascota Kami y los logotipos de oh-my-hermes y omher son activos de marca del proyecto y no están cubiertos por la licencia MIT; consulta [Trademarks](apps/omher/THIRD_PARTY_NOTICES.md#trademarks).<br>
Desarrollado en abierto con [nuestros colaboradores](https://github.com/rlaope/oh-my-hermes/graphs/contributors) como parte de [Team Art & Engineering](https://rlaope.github.io/artengine-lab/).
