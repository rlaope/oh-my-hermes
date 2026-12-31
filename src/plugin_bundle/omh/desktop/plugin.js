// The OMH desktop half: the HUD the OMH TUI draws (src/tui/panels.py),
// redrawn for Hermes Desktop as a right-hand pane and a status-bar item. It
// reads like the app's own right-hand panes (Files, Review): the app's sans,
// row heights, hover rows and small section labels (the owner's call of
// 2026-11-21). Its colours are the OMH TUI's default look (spectrum), mixed
// from the app's theme tokens so it holds in light and dark (2026-11-22).
//
// The pane reads top to bottom: one line of state (`OMH  2 running`), the
// scope it covers (`this session` or `all sessions`), the few findings worth
// a badge, then five sections, always the same five in the same order (the
// owner's call of 2026-11-10: a block that comes and goes with the data reads
// as the pane changing its mind). USAGE is the focused chat's own figures;
// CATCHES what OMH caught earlier in the session, a history; PLAN the plan as
// it stands now; DAG the session's one graph, whatever made it, drawn as
// cards folded by layer, with a timeline of when each lane started and ended;
// AGENTS the subagents the graph does not draw and the routes OMH dispatched.
// A section with nothing to say draws its empty line; until this chat's poll
// lands it reads as pending, and where the reader cannot answer it says that
// instead of showing another chat's answer. Each section folds, and the
// folds and the DAG view's options are kept in the app's local storage.
// A subagent a drawn DAG run binds is a node of DAG; every other one is a row
// of AGENTS (a few, then `+N more`), so a subagent the run did not orchestrate
// is never drawn as if it were part of it. Maestro and Kanban rows follow,
// because nothing in Desktop draws the routes OMH chose. AGENTS can switch to
// every chat's subagents, each row naming its chat; that choice is kept with
// the folds.
//
// Each colour has one meaning, through theme tokens only: the accent for
// what is running (the timeline's strip shades it by how many run at
// once), yellow for waiting, blocked or a warning, red for failed
// (and for yolo, shown only while it is on), green for done DAG work (the
// owner's call of 2026-11-10), and the text greys for other done words,
// skipped and everything neutral. Monospace is kept for ids, model and route
// names and figures, and the drawing; words are set in the app's sans. Every
// word the pane colours reads at 4.5:1 or better on Desktop's light and dark
// panes: the yellow for words is the theme's yellow mixed toward the primary
// text, and no word takes the faintest text token. No gradient, glow or band.
//
// The redesigned shell (Hermes Desktop 2026-12, `data-shell='portal'` on the
// root) has its own roles, and under it the pane takes them instead of the
// spectrum: the shell's fonts, hairlines, ink for labels and for what is
// picked, its one blue for what runs, its status family, and radius by role.
// The rules for it sit at the end of the stylesheet behind that gate, so a
// classic window reads none of them. Its side panel is narrower than the
// classic pane, so a pane under 300px lays its rows out for that width.
//
// Plain ESM, loaded uncompiled through the app's disk-plugin door: only
// '@hermes/plugin-sdk', 'react' and 'react/jsx-runtime' resolve, and JSX
// syntax is a SyntaxError there, so the tree is written with jsx()/jsxs().
// The file is checked for both angle brackets (the one JSX opens with, and
// its mirror), so every function is written with the function keyword and
// every comparison goes through `exceeds` and `reaches` below.
//
// Tailwind never scans a disk plugin, so the pane's own classes live in a
// style element this file appends on register and removes on dispose. Every
// colour resolves through the app's theme tokens (var(--ui-*)), never a
// literal.
//
// Visible words go through `t`: English, Korean and Chinese tables, registered
// with the app's plugin i18n door when the host has one (so the app's own
// language setting picks the table), and the English table otherwise.
//
// Electron copies this file from plugins/omh/desktop/ to desktop-plugins/omh/
// beside a .hermes-package.json marker, and that marker keeps the half OFF
// until the user switches it on under Capabilities, then Plugins. Every
// figure shown comes from the sibling backend (dashboard/plugin_api.py)
// through ctx.rest('/hud'), which reaches /api/plugins/omh/hud inside the
// gateway process; nothing is computed here beyond formatting and counting
// the rows the reader sent, so a number the reader did not produce is never
// displayed. The usage board at the top is the one exception: it shows the
// focused chat's own figures from what the host already holds (its streamed
// usage and its context breakdown), beside the chat's recorded row the
// reader sends, and times the wait for a turn's first token from the gateway
// events this window sees. The DAG timeline is the second: from each lane's
// elapsed time and end, it places the lanes on the clock and works out the
// run's idle time, how many lanes ran at once and each lane's wait on its
// upstream. A running lane's start is the pane's receive time less what the
// reader counted, so it can sit a poll late. Where a figure would rest on a
// lane with no clock or a cut graph, the pane says so or shows none.
//
// The DAG page (`/omh-dag`, a rail entry named DAG) is the same graph with the
// room the pane lacks, on a host that has the routes and sidebar nav areas:
// the dag-ulw runs of every chat from `/runs`, live ones first, and the picked
// run from `/run` in full: its goal, counts, verdict and criteria, the graph
// drawn by the pane's own view, and beside it the picked node's attempts,
// park, handoff text and pull-request links. A chat row whose chat has a live
// run carries a done/total chip that opens the page on that run, where the
// host has the session row areas. One `/runs` poll for the window feeds the
// page's list and every row's chip; it stops while the window is hidden or
// nobody reads it. Each newer SDK export is read off the namespace import and
// checked, so a host without one still registers the pane and the status item.
import * as sdk from '@hermes/plugin-sdk'
import {
  Badge,
  GlyphSpinner,
  host,
  PANES_AREA,
  Skeleton,
  STATUSBAR_AREAS,
  StatusDot,
  Tip,
  useQuery,
  useValue
} from '@hermes/plugin-sdk'
import { useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

export const PLUGIN_ID = 'omh'
export const PANE_ID = 'hud'
// The floor: an OAuth remote has no socket, so polling is the only feed.
export const POLL_MS = 5000
// While the focused chat's turn runs, the plan and the lanes move by the
// second; at rest the floor is enough.
export const BUSY_POLL_MS = 2000
// The event `omh_dag` sends through Hermes' plugin event API after a call that wrote a run's record.
export const DAG_CHANGED_EVENT = 'plugin.omh.dag.changed'
// How often the DAG page's reads look again once that event has been seen arriving in this window.
export const PUSHED_POLL_MS = 15000
let pushSeen = false
export const STYLE_ID = 'omh-desktop-pane-style'
export const PANE_WIDTH = '320px'
// The TUI's plan window: eight items anchored just before the first
// unfinished one, the rest folded into earlier/later counts.
export const PLAN_WINDOW_ROWS = 8
// Every pane section is drawn on every poll, in one order; one with nothing to
// say draws its empty line, never nothing. Which ones the person folded, and
// how the DAG view is set, persist in the app's local storage.
export const SECTION_ORDER = ['usage', 'catches', 'plan', 'dag', 'agents']
const FOLD_STORE = 'omh-pane-folds'
const DAG_VIEW_STORE = 'omh-pane-dag-view'
// Whether AGENTS lists this chat's subagents or every chat's (`{ all: true }`).
const AGENTS_SCOPE_STORE = 'omh-pane-agents-scope'
// The DAG page's contribution id and its route: one segment, as the host's routes area takes it.
export const PAGE_ID = 'dag'
export const PAGE_PATH = '/omh-dag'

// Bound in register(); ctx.rest is scoped to this plugin's namespace.
let rest = null
let scopedRestSupported = false

// On an SDK with explicit REST scopes the page owns its machine selection.
// Other releases route plugin REST to the focused agent, just like the HUD.
const machineCatalog = { entries: [], routes: [], scope: null, error: '', ready: false }
const machineListeners = new Set()
let catalogGeneration = 0

function notifyMachines() {
  machineListeners.forEach(function (listen) { listen() })
}

export async function refreshMachines() {
  const generation = ++catalogGeneration
  if (typeof host.connections !== 'function' || typeof host.profileRoutes !== 'function') {
    machineCatalog.error = t('machineUpdateRegistry')
    machineCatalog.ready = true
    notifyMachines()
    return
  }
  try {
    const connections = await host.connections()
    // Reachability is a snapshot, not permission to fall back to another host.
    const roster = typeof host.agents === 'function' ? await host.agents().catch(function () { return null }) : null
    const routes = await host.profileRoutes()
    if (generation !== catalogGeneration) return
    const previousRoute = machineRoute(machineCatalog.scope)
    machineCatalog.entries = rows(connections).map(function (entry) {
      const source = rows(roster && roster.sources).find(function (item) { return item.connectionId === entry.id })
      return { id: entry.id, label: entry.label || entry.id, kind: entry.kind,
        status: source ? source.reachable ? 'machineConnected' : source.error === 'connect-on-demand' ? 'machineOnDemand' : 'machineDisconnected' : 'machineUnknown' }
    })
    machineCatalog.routes = rows(routes)
    machineCatalog.ready = true
    machineCatalog.error = scopedRestSupported ? '' : t('machineUpdateScope')
    if (!machineCatalog.scope && scopedRestSupported) {
      const owner = focusedHudScope()
      const active = typeof host.activeConnectionId === 'function' ? host.activeConnectionId() : null
      const target = owner ? owner.connectionId : active || 'local'
      selectMachine(target, owner ? owner.profile : host.state.profile ? host.state.profile.get() : '')
    } else if (machineCatalog.scope && !machineCatalog.scope.profile) {
      selectMachine(machineCatalog.scope.connectionId)
    } else if (machineCatalog.scope) {
      const nextRoute = machineRoute(machineCatalog.scope)
      if (JSON.stringify(previousRoute) !== JSON.stringify(nextRoute)) {
        // Discovery completes an exact pending intent; losing a known route
        // invalidates that run and every action captured from its history.
        resetPageScope(!previousRoute && !!nextRoute)
      }
      machineCatalog.error = machineScopeNotice()
      resumeScopedRuns()
    }
  } catch (error) {
    if (generation !== catalogGeneration) return
    machineCatalog.ready = true
    machineCatalog.error = t('machineRegistryError', { message: errorText(error) })
  }
  notifyMachines()
}

export function machineSelection() {
  return machineCatalog.scope ? { ...machineCatalog.scope } : null
}

function machineRoute(scope) {
  if (!scope || !machineCatalog.ready || !machineCatalog.entries.some(function (entry) { return entry.id === scope.connectionId })) return null
  return machineCatalog.routes.find(function (route) { return route.connectionId === scope.connectionId && route.profile === scope.profile }) || null
}

function machineScopeNotice() {
  if (!machineCatalog.ready) return t('machinePending')
  const scope = machineCatalog.scope
  if (!scope) return ''
  if (!machineCatalog.entries.some(function (entry) { return entry.id === scope.connectionId })) return t('machineRemoved')
  return machineRoute(scope) ? '' : t('machineProfilesUnavailable')
}

function resetPageScope(keepPick) {
  runsEpoch += 1
  runSnapshots.clear()
  runsReading = false
  runsStale = false
  pushSeen = false
  stopRuns()
  noteRuns(null, null)
  if (!keepPick) setPagePick({})
}

function resumeScopedRuns() {
  if (!runsListeners.size || (scopedRestSupported ? !machineRoute(machineCatalog.scope) : hudOwnerPending())) return
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') document.addEventListener('visibilitychange', onWindowVisibility)
  if (runsTimer === null && !runsReading) readRuns()
}

export function selectMachine(connectionId, preferredProfile) {
  if (!scopedRestSupported || typeof connectionId !== 'string' || !connectionId) return
  const available = machineCatalog.routes.filter(function (route) { return route.connectionId === connectionId })
  const route = available.find(function (item) { return item.profile === 'default' }) || available[0]
  // A provided profile is an exact owner, not a preference to silently replace.
  // No route is also an explicit selection: no guessed profile or ambient read.
  const next = { connectionId, profile: preferredProfile || (route ? route.profile : '') }
  const changed = JSON.stringify(next) !== JSON.stringify(machineCatalog.scope)
  machineCatalog.scope = next
  machineCatalog.error = machineScopeNotice()
  if (changed) resetPageScope(false)
  notifyMachines()
  resumeScopedRuns()
}

function useMachines() {
  const [, setSeen] = useState(0)
  useEffect(function () {
    const changed = function () { setSeen(function (value) { return value + 1 }) }
    machineListeners.add(changed)
    refreshMachines()
    return function () { machineListeners.delete(changed) }
  }, [])
  return machineCatalog
}

function MachineSelector({ catalog }) {
  const scope = catalog.scope
  const routes = scope ? catalog.routes.filter(function (route) { return route.connectionId === scope.connectionId }) : []
  const options = catalog.entries.map(function (entry) {
    return node('option', { value: entry.id }, `${entry.label} · ${t(entry.status)}`, entry.id)
  })
  const profileOptions = routes.map(function (route) {
    return node('option', { value: route.profile }, `${route.targetProfile || route.profile} · ${scope.connectionId}`, route.profile)
  })
  if (scope && !routes.some(function (route) { return route.profile === scope.profile })) profileOptions.unshift(node('option', { value: scope.profile }, scope.profile || t('machineProfilesUnavailable')))
  const owner = !scopedRestSupported && focusedHudScope()
  const source = owner && catalog.entries.find(function (entry) { return entry.id === owner.connectionId })
  const current = owner ? `${source ? source.label : owner.connectionId} · ${owner.profile}` : t(scopedRestSupported ? 'machinePending' : 'machineCurrent')
  if (!scope) options.unshift(node('option', { value: '' }, current))
  else if (!catalog.entries.some(function (entry) { return entry.id === scope.connectionId })) options.unshift(node('option', { value: scope.connectionId }, `${scope.connectionId} · ${t(catalog.ready ? 'machineRemovedStatus' : 'machinePending')}`))
  return node('div', { className: 'omh-pane-page-machines' }, [
    node('label', { className: 'omh-pane-machine-label' }, [t('machineLabel'), node('select', {
      'aria-label': t('machineLabel'), title: owner ? catalog.error : undefined, value: scope ? scope.connectionId : '', disabled: !scopedRestSupported || !catalog.entries.length,
      onChange: function (event) { selectMachine(event.target.value) }
    }, options)], 'machine'),
    scope ? node('label', { className: 'omh-pane-machine-label' }, [t('machineProfileLabel'), node('select', {
      'aria-label': t('machineProfileLabel'), value: scope.profile,
      onChange: function (event) { selectMachine(scope.connectionId, event.target.value) }
    }, profileOptions)], 'profile') : null,
    node('button', { type: 'button', className: 'omh-pane-page-act', onClick: refreshMachines }, t('machineRefresh'), 'refresh'),
    catalog.error && !(owner && catalog.error === t('machineUpdateScope')) ? node('p', { className: 'omh-pane-page-line', role: 'status' }, catalog.error, 'error') : null
  ])
}
// Bound in register() when the host offers ctx.i18n; the local table otherwise.
let pluginI18n = null
// Bound in register() when the host offers ctx.os.openExternal: the one door a pull-request link leaves the app by.
let openExternal = null
// True while the DAG page's route is registered and the host can navigate to it: the pane's link to the page and the
// chat rows' chip are drawn only then.
let pageReachable = false

// Every comparison in the file goes through these two, so neither angle
// bracket appears in it. NaN answers false, as the operators would.
export function exceeds(a, b) {
  return Math.sign(a - b) === 1
}

export function reaches(a, b) {
  const sign = Math.sign(a - b)
  return sign === 1 || sign === 0
}

function own(object, key) {
  return Object.prototype.hasOwnProperty.call(object, key)
}

function rows(value) {
  return Array.isArray(value)
    ? value.filter(function (row) {
        return row !== null && typeof row === 'object'
      })
    : []
}

function countOf(list, predicate) {
  return list.filter(predicate).length
}

// `dagRun` names the dag run to draw in place of the newest one; `dagOpen`, the
// layers the pane holds open (`1,4`), which the reader sends whole.
export function hudPath(sessionId, dagRun, dagOpen) {
  const query = []
  if (sessionId) query.push(`session=${encodeURIComponent(sessionId)}`)
  if (dagRun) query.push(`dag_run=${encodeURIComponent(dagRun)}`)
  if (dagOpen) query.push(`dag_open=${encodeURIComponent(dagOpen)}`)
  return query.length ? `/hud?${query.join('&')}` : '/hud'
}

function focusedHudScope() {
  const owner = host.state.focusedSessionOwner ? host.state.focusedSessionOwner.get() : null
  return owner && owner.connectionId && owner.profile ? { connectionId: owner.connectionId, profile: owner.profile } : null
}

function hudOwnerPending() {
  if (!host.state.focusedSessionOwner) return false
  const owner = host.state.focusedSessionOwner.get()
  return !owner || !owner.connectionId || !owner.profile
}

async function fetchHud(sessionId, dagRun, dagOpen, scope) {
  if (!rest) {
    throw new Error('omh plugin context is not registered')
  }
  const current = function () { return JSON.stringify(scope || null) === JSON.stringify(focusedHudScope()) }
  if (hudOwnerPending()) throw new Error(t('machineOwnerPending'))
  if (scope && !current()) throw new Error('HUD scope changed')
  const data = await rest(hudPath(sessionId, dagRun, dagOpen), scopedRestSupported && scope ? { scope } : undefined)
  if (hudOwnerPending()) throw new Error(t('machineOwnerPending'))
  if (scope && !current()) throw new Error('HUD scope changed')
  return data
}

// One run in full, named as `/runs` listed it: its session key directory and its run id.
export function runPath(key, run) {
  return `/run?key=${encodeURIComponent(key)}&run=${encodeURIComponent(run)}`
}

// A request owns its source before any promise is queued. Neither its reply nor
// its error may publish after a machine/profile switch, even back to the first source.
async function pageRead(path, scope, epoch) {
  if (epoch !== runsEpoch) throw new Error('DAG scope changed')
  if (!rest) throw new Error('omh plugin context is not registered')
  if (!scope && hudOwnerPending()) throw new Error(t('machineOwnerPending'))
  if (scope && !machineRoute(scope)) throw new Error(t('machineProfilesUnavailable'))
  const data = await rest(path, scope ? { scope } : undefined)
  if (epoch !== runsEpoch) throw new Error('DAG scope changed')
  if (!scope && hudOwnerPending()) throw new Error(t('machineOwnerPending'))
  if (scope && !machineRoute(scope)) throw new Error(t('machineProfilesUnavailable'))
  return data
}

// A small JSON record in the app's local storage; an empty one where storage
// is missing (the node harness) or holds something unreadable.
export function readStore(key) {
  try {
    const value = JSON.parse(globalThis.localStorage.getItem(key) || '{}')
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
  } catch (error) {
    return {}
  }
}

function writeStore(key, value) {
  try {
    globalThis.localStorage.setItem(key, JSON.stringify(value))
  } catch (error) {
    // No storage: the choice lasts this window only.
  }
}

// ---------------------------------------------------------------------------
// Words. `t(key, vars)` fills `{name}` from vars; a message may also be a
// function of vars, the shape the app's plugin i18n accepts too, which is
// how a count picks its singular. A key Korean lacks reads in English.
// ---------------------------------------------------------------------------

export function plural(count, noun) {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

export const EN = {
  pgOriginal: 'Open original session',
  pgOriginalFailed: 'The original session did not open: {message}',
  pgMissingRun: 'This run is no longer in the list. Select another run or refresh.',
  pgChangedRun: 'The run changed. Select it again.',
  machineLabel: 'Machine',
  machineOwnerPending: 'Focused chat owner is unresolved. Waiting for its machine and profile.',
  machineProfileLabel: 'Profile',
  machineRefresh: 'Refresh machines',
  machineCurrent: 'Current app scope',
  machinePending: 'Loading machines…',
  machineConnected: 'connected',
  machineDisconnected: 'disconnected',
  machineOnDemand: 'on demand',
  machineUnknown: 'status unknown',
  machineRemovedStatus: 'removed',
  machineUpdateRegistry: 'Update Hermes Desktop to select saved machines. Showing current app scope only.',
  machineUpdateScope: 'Update Hermes Desktop: this build cannot target plugin REST at a selected machine. Showing current app scope only.',
  machineRemoved: 'Selected machine was removed. Choose another saved machine.',
  machineProfilesUnavailable: 'Profiles for this machine are unavailable. Connect it in Hermes and refresh.',
  machineRegistryError: 'Machine registry unavailable: {message}. Refresh to retry.',
  brand: 'OMH',
  stateIdle: 'idle',
  stateActive: 'active',
  stateRunning: '{count} running',
  stateBlocked: '{count} blocked',
  stateFailed: '{count} failed',
  stateDone: '{count} done',
  stateGateway: 'gateway {state}',
  gatewayConnecting: 'connecting',
  gatewayClosed: 'closed',
  gatewayError: 'error',
  gatewayOffline: 'offline',
  stateReaderError: 'reader error',
  stateUnavailable: 'unavailable',
  scopeSession: 'this session',
  scopeAll: 'all sessions',
  noticeBackend: 'OMH backend: {message}',
  chipRepeat: '🔁 ×{count}',
  chipRepeatCycle: 'cycle-of-{period}',
  chipRepeatBlocked: 'blocked',
  chipRepeatApproval: 'approval',
  chipBoard: 'board {detail}',
  chipBoardIdle: 'board idle',
  chipDispatcher: 'no board dispatcher',
  chipTools: '⚙ {count} · {elapsed}',
  chipYolo: 'yolo on',
  chipShot: 'parallel shot ×{count}',
  chipShotAgo: 'parallel shot ×{count} ({age} ago)',
  sectionCatches: 'CATCHES',
  sectionPlan: 'PLAN',
  sectionDag: 'DAG',
  catchLoop: 'loop stopped: same call ×{laps}',
  catchCycle: 'loop stopped: {period} calls ×{laps}',
  catchReread: 're-read → line {offset}',
  catchPlan: 'kept going: {count} open',
  catchWait: 'wait with nothing to wake it',
  planEmptyTitle: 'No plan yet',
  planEmptyDescription: 'Starts when an OMH workflow runs or a todo checklist is created.',
  planNativeTitle: 'in Hermes todos',
  planWaiting: '{count} waiting',
  planSkipped: '({count} skipped)',
  planNoteSkipped: '↳ {reason}',
  planNoteWaiting: '⏳ {reason}',
  planNoteUnchanged: 'unchanged {age}',
  planFoldDone: '✓ {count} done',
  planFoldEarlier: function (vars) {
    return `… ${plural(vars.count, 'earlier task')}`
  },
  planFoldLater: function (vars) {
    return `… ${plural(vars.count, 'later task')}`
  },
  untitled: 'untitled',
  subagentsSummary: function (vars) {
    return plural(vars.count, 'subagent')
  },
  subagentsMore: '+{count} more',
  dagDefaultName: 'delegation',
  dagDone: 'done {done}/{total}',
  dagPickLabel: 'Show another DAG of this session',
  dagPickOption: '{name} · {state} · {count} nodes',
  dagPickLatest: ' · latest',
  dagStateCount: '{count} {state}',
  dagUnchecked: '{count} handoff not checked',
  graphRuntimeName: 'runtime graph',
  graphMore: '+{count} more',
  graphWaitingOn: 'waiting on {nodes}',
  graphSinceOutput: '{age} since new output',
  statusPlan: 'plan {done}/{total}',
  detailPlan: 'plan {title} {done}/{total}',
  detailPlanFinished: 'plan {title} finished',
  detailPlanNative: 'plan in Hermes todos',
  spinnerLabel: 'running',
  rowTools: function (vars) {
    return plural(vars.count, 'tool')
  },
  rowTurn: 'turn {count}',
  rowTurnTools: '{turn} ({tools})',
  rowTokens: '{count} tok',
  rowTokensPerSecond: '{count} tok/s',
  rowCache: 'cache {percent}%',
  rowContext: 'ctx {percent}%',
  rowFallback: 'fallback:{count}',
  wordRunning: 'running',
  wordStuck: 'stuck',
  wordBlocked: 'blocked',
  wordStale: 'stale',
  wordWaiting: 'waiting',
  wordInterrupted: 'interrupted',
  wordFailed: 'failed',
  wordDone: 'done',
  wordCompleted: 'completed',
  wordArchived: 'archived',
  wordSkipped: 'skipped',
  wordPlanned: 'planned',
  wordQueued: 'queued',
  wordDispatched: 'dispatched',
  wordUnknown: 'unknown',
  wordReview: 'review',
  wordTodo: 'todo',
  wordTriage: 'triage',
  wordScheduled: 'scheduled',
  wordReady: 'ready',
  wordPending: 'pending',
  wordCapabilitySnapshotInvalid: 'capability snapshot invalid',
  wordOwnerProfileRenamed: 'owner profile renamed',
  wordRouteUnresolved: 'route unresolved',
  wordModalityUnknown: 'modality unknown',
  wordModalityUnsupported: 'modality unsupported',
  wordModalityTransformationUnobserved: 'modality transformation unobserved',
  wordExecutorNotReady: 'executor not ready',
  wordUnsupportedForLocalDispatch: 'unsupported for local dispatch',
  wordWorktreeFailed: 'worktree failed',
  wordNotSelected: 'not selected',
  wordModelChoiceRequired: 'model choice required',
  wordPreparedNotObserved: 'prepared not observed',
  wordAwaitingInput: 'awaiting input',
  wordPermissionBlocked: 'permission blocked',
  wordAccountLimit: 'account limit',
  wordDataMissing: 'data missing',
  wordProgressStalled: 'progress stalled',
  reasonNoNewOutput: 'no new output',
  reasonPromptAtEnd: 'prompt at end',
  reasonRepeatedError: 'repeated error: {detail}',
  reasonAccountLimit: 'account limit: {detail}',
  reasonPermissionBlocked: 'permission blocked: {detail}',
  reasonDataMissing: 'data missing: {detail}',
  costActual: 'actual',
  costEstimated: 'estimated',
  costIncluded: 'included',
  costUnknown: 'unknown',
  costEstimatedFromListPrice: 'estimated from list price',
  costReportedByGateway: 'reported by gateway',
  routeUnassigned: 'unassigned',
  dgTokens: 'Tokens',
  dgTokensSub: '↑{prompt} ↓{out}',
  dgCacheHit: 'Cache hit',
  dgCacheHitSub: '{read} / {prompt}',
  dgCost: 'Cost',
  dgCostSub: '{priced}/{total} priced',
  dgCostNone: 'no usage yet',
  dgNodeTime: 'Node time',
  dgNodeTimeSub: '{count}/{total} timed',
  dgWaitsOn: function (vars) {
    return `Waits on ${plural(vars.count, 'lane')}`
  },
  dgAfter: '← {nodes}',
  dgClose: 'Close',
  dgLayer: 'layer {count}',
  dgOutsideDag: 'Outside DAG',
  dgTimeline: 'Timeline',
  dgGraph: 'Graph',
  dgStartedAt: 'Started',
  dgEndedAt: 'Ended',
  dgNow: 'now',
  dgLayerShort: 'L{count}',
  dgOutsideShort: 'out',
  dgAtOnce: '{count} at once',
  dgAtOnceRange: '{low}–{high} at once',
  dgAtOnceLegend: 'running at once',
  dgIdleLabel: 'idle',
  dgPeakLabel: 'peak',
  dgGapLabel: 'no drawn node ran',
  dgPartialTip: 'Drawn from the timed nodes shown: a hidden or untimed node may have run in a gap',
  dgWaitLabel: 'waited on upstream',
  dgMoreLanes: '+{count} more',
  dgNotStarted: 'model ? (not started)',
  dgNotStartedTip: 'No child has started this node; Hermes has recorded no model yet',
  dgModelTip: 'model recorded for the child session',
  dgElapsed: 'Elapsed',
  dgOutput: 'Output',
  dgUnpriced: 'unpriced',
  dgCacheRead: 'Cache read',
  dgInput: 'Uncached input',
  dgCacheWrite: 'Cache write',
  dgUsageTip: 'Percentages are of prompt tokens (uncached input + cache read + cache write); output is listed apart',
  dgDependsOn: 'Depends on',
  dgBlocks: 'Next · {count} downstream',
  dgRepair: 'repair',
  dgExtend: 'extend',
  dgSession: 'session {tail}',
  dgStats: 'Stats',
  dgModels: function (vars) {
    return plural(vars.count, 'model')
  },
  dgByModel: 'By model',
  dgNodes: '#',
  dgModelRowTip: "Click to highlight this model's nodes in the graph",
  dgCriticalPath: 'Critical path',
  dgBottlenecks: 'Bottlenecks',
  dgBlocksTitle: '{title} (blocks {count})',
  dgHighlight: 'Highlight',
  dgClearHighlight: 'Clear highlight',
  dgNote: 'Cost counts only what Hermes priced; unpriced tokens stay tokens. Cache hit = cache read ÷ prompt tokens.',
  sectionUsage: 'USAGE',
  ubCalls: function (vars) {
    return plural(vars.count, 'call')
  },
  ubContext: 'Context',
  ubContextSub: '{used} of {max}',
  ubSpeed: 'TPS',
  ubSpeedSub: 'avg call {latency}',
  ubTtft: 'TTFT',
  ubTtftAvg: 'avg {avg} · {count} turns',
  ubFree: 'Free window',
  ubScope: 'Usage scope',
  ubMain: 'Main',
  ubWithSubs: '+ subagents ({count})',
  ubParts: 'Prompt composition',
  ubPartsPending: 'after the next turn',
  ubSourceGateway: 'live',
  ubSourceRecorded: 'recorded',
  ubSourceStream: 'stream',
  ubNote: "TTFT runs from send to the last turn's first streamed token, as this window saw it; tool time before that token counts. Cost counts only what Hermes priced. live: the gateway's counters · recorded: what Hermes stored for this chat · stream: the status-bar feed.",
  ubEmpty: 'Nothing recorded for this chat yet',
  ubNoChat: 'Open a chat to see its usage',
  sectionAgents: 'AGENTS',
  agentsEmpty: 'No subagents or routes in this session',
  agentsScope: 'Agents scope',
  agentsThisChat: 'This session',
  agentsAllChats: 'All sessions',
  agentsAllEmpty: 'No subagents in any session',
  agentsAllPending: 'Reading every session…',
  agentsAllUnavailable: 'Not available: the OMH backend did not answer for every session',
  agentsInThisChat: 'in this session',
  agentsInChat: 'in {chat}',
  agentsInOtherChat: 'in another session',
  agentsInDag: function (vars) {
    return `${plural(vars.count, 'subagent')} shown in DAG above`
  },
  agentsInDagDescription: 'Subagents outside the DAG and OMH routes appear here.',
  catchesEmpty: 'Nothing caught in this session',
  planNativeHeld: 'Steps are in the Hermes todos above the composer',
  dagEmptyTitle: 'No DAG in this session',
  dagEmptyDescription: 'A delegated workflow draws its graph here.',
  dagEmptyRuns: 'Earlier runs are in the menu.',
  dagCountsOnly: function (vars) {
    return `${plural(vars.total, 'node')} in ${plural(vars.layers, 'layer')}: too many to draw here`
  },
  sectionPending: 'reading…',
  sectionUnavailable: 'Not available: the OMH backend did not answer',
  foldToggle: 'Fold or unfold',
  dgLayerFold: function (vars) {
    return `layer ${vars.layer} · ${plural(vars.count, 'node')}`
  },
  dgLayerTip: 'Click to fold or unfold this layer',
  dgView: 'View',
  dgViewLabel: 'DAG view options',
  dgFoldMode: 'Layers',
  dgFoldAuto: 'Auto',
  dgFoldActive: 'Focus',
  dgFoldOpen: 'Unfold all',
  dgFoldClosed: 'Fold all',
  dgFoldAutoTip: 'Fold finished and far-off layers',
  dgFoldActiveTip: 'Open the running layers and the layers just before and after them',
  dgFoldOpenTip: 'Open every layer',
  dgFoldClosedTip: 'Fold every layer but the running and returned work',
  dgShowLabel: 'Show',
  dgShowFigures: 'Figures',
  dgShowStats: 'Stats',
  dgShowImplied: 'Implied edges',
  dgShowCompact: 'Compact cards',
  brandName: 'oh-my-hermes',
  tipBoard: 'Kanban board',
  tipQueued: 'queued',
  tipRunning: 'running',
  tipBlocked: 'blocked',
  tipTools: 'Tool calls',
  tipOpenCalls: 'open',
  tipOldest: 'oldest open',
  tipState: 'state',
  figTokens: 'tokens',
  figCache: 'cache',
  figNodeTime: 'node time',
  figNodes: function (vars) {
    return plural(vars.count, 'node')
  },
  wordParked: 'parked',
  pgTitle: 'DAG',
  pgSummary: '{live} live · {total} listed',
  rvSince: 'Since {time}',
  rvMore: '+{count} more',
  rvAttempt: 'attempt {number}',
  rvResult: '{step} · {state}',
  rvDependency: '{step} {state}. {next} depends on it.',
  rvCheck: '{step} is parked. Wake time: {time}.',
  rvPaused: 'Run paused',
  rvCancelled: 'Run cancelled',
  rvUnavailable: 'Run status unavailable',
  rvPassed: 'Work complete. Verification passed.',
  rvReported: 'Work complete. OMH did not see every criterion pass itself.',
  rvUnverified: 'Work complete. Verification is incomplete.',
  rvUnmet: 'Work complete. Unmet criterion: {criterion}',
  rvUnobserved: 'Work complete. No verification recorded for {criterion}.',
  rvHeld: 'held',
  rvReturned: 'returned',
  rvCancelledStep: 'cancelled',
  pgLive: 'Live',
  pgEarlier: 'Earlier',
  pgEmptyTitle: 'No DAG runs yet',
  pgEmptyDescription: 'A dag-ulw run started in any session is listed here.',
  pgTruncated: 'The list is cut at its limit: older runs are not shown.',
  pgAgo: '{time} ago',
  pgRunUnreadable: 'This run cannot be shown',
  pgNoNodes: 'This run has no node to draw.',
  pgGoal: 'Goal',
  pgVerdict: 'Verdict',
  pgVerdictVerified: 'verified',
  pgVerdictReported: 'reported',
  pgVerdictUnverified: 'unverified',
  pgVerdictVerifyFailed: 'verify failed',
  rrInspect: "Inspect step",
  rrFollowing: "Downstream",
  rrRouting: "Execution details",
  rrSeen: "Observed {time}",
  rrStale: "Refresh failed · showing last observation",
  rrProgress: "{done} of {total} criteria met ({observed} observed, {reported} reported)",
  rrList: "Steps",
  rrStage: "Step details",
  rrGap: "This step is no longer in this run.",
  rrExpand: "View in DAG",
  rrRelated: "{name} · {count} waiting directly on this step",
  rrHold: "{name} · parked",
  rrNode: "{step} · {state}",
  pgCriteria: 'Criteria',
  pgCriterionObserved: 'met (observed)',
  pgCriterionReported: 'met (reported)',
  pgCriterionUnmet: 'unmet',
  pgCriterionUnobserved: 'unobserved',
  pgCriterionOpen: 'not judged',
  pgSuperseded: function (vars) {
    return `${plural(vars.count, 'superseded node')} not drawn`
  },
  pgNodeHint: 'Pick a node to read its attempts, handoff and links.',
  pgRole: 'Role',
  pgModel: 'Model',
  pgProvider: 'Provider',
  pgRoute: 'Route',
  pgAttempts: 'Attempts',
  pgAttemptNone: 'Not handed out yet.',
  pgAttemptOpen: 'open',
  pgParked: 'Parked',
  pgParkHandle: 'Waits on',
  pgParkWake: 'Wake',
  pgParkAsked: 'Wake asked for',
  pgParksLeft: 'Parks left',
  pgHandoff: 'Handoff',
  pgHandoffAbsent: 'No handoff to show: none was written yet, or the run keeps its handoffs on another machine.',
  pgHandoffCut: 'Cut: the handoff is longer than the part shown.',
  pgHandoffEmpty: 'The handoff is empty.',
  pgLinks: 'Pull requests',
  pgOpenChild: 'Open child session',
  pgOpenChildFailed: 'The child session did not open: {message}',
  pgOpenPage: 'Open in DAG page',
  pgBadgeTip: 'DAG {title} · {state}: open in the DAG page',
}

export const KO = {
  pgOriginal: '원래 대화 열기',
  pgOriginalFailed: '원래 대화를 열지 못했습니다. {message}',
  pgMissingRun: '목록에 해당 작업이 없습니다. 다른 작업을 선택하거나 새로고침하세요.',
  pgChangedRun: '작업이 변경됐습니다. 다시 선택하세요.',
  machineLabel: '기기',
  machineOwnerPending: '현재 대화의 소유 기기와 프로필을 확인하는 중입니다.',
  machineProfileLabel: '프로필',
  machineRefresh: '기기 새로고침',
  machineCurrent: '현재 앱 범위',
  machinePending: '기기를 불러오는 중…',
  machineConnected: '연결됨',
  machineDisconnected: '연결 끊김',
  machineOnDemand: '필요할 때 연결',
  machineUnknown: '상태 알 수 없음',
  machineRemovedStatus: '삭제됨',
  machineUpdateRegistry: '저장된 기기를 선택하려면 Hermes Desktop을 업데이트하세요. 현재 앱 범위만 표시합니다.',
  machineUpdateScope: 'Hermes Desktop을 업데이트하세요. 이 버전은 선택한 기기로 플러그인 REST를 보낼 수 없어 현재 앱 범위만 표시합니다.',
  machineRemoved: '선택한 기기가 삭제되었습니다. 다른 저장된 기기를 선택하세요.',
  machineProfilesUnavailable: '이 기기의 프로필을 사용할 수 없습니다. Hermes에서 연결한 뒤 새로고침하세요.',
  machineRegistryError: '기기 목록을 사용할 수 없습니다: {message}. 새로고침하여 다시 시도하세요.',
  brand: 'OMH',
  stateIdle: '유휴',
  stateActive: '활성',
  stateRunning: '{count}개 실행 중',
  stateBlocked: '{count}개 막힘',
  stateFailed: '{count}개 실패',
  stateDone: '{count}개 완료',
  stateGateway: '게이트웨이 {state}',
  gatewayConnecting: '연결 중',
  gatewayClosed: '닫힘',
  gatewayError: '오류',
  gatewayOffline: '오프라인',
  stateReaderError: '리더 오류',
  stateUnavailable: '사용할 수 없음',
  scopeSession: '이 세션',
  scopeAll: '모든 세션',
  noticeBackend: 'OMH 백엔드: {message}',
  chipRepeat: '🔁 ×{count}',
  chipRepeatCycle: '{period}개 주기',
  chipRepeatBlocked: '차단됨',
  chipRepeatApproval: '승인 필요',
  chipBoard: '보드 {detail}',
  chipBoardIdle: '보드 유휴',
  chipDispatcher: '보드 디스패처가 보이지 않음',
  chipTools: '⚙ {count} · {elapsed}',
  chipYolo: 'yolo 켜짐',
  chipShot: '병렬 호출 ×{count}',
  chipShotAgo: '병렬 호출 ×{count} ({age} 전)',
  sectionCatches: '잡아낸 실수',
  sectionPlan: '계획',
  sectionDag: 'DAG',
  catchLoop: '같은 호출 {laps}번 반복을 멈춤',
  catchCycle: '호출 {period}개가 {laps}번 반복된 루프를 멈춤',
  catchReread: '다시 읽기를 {offset}번째 줄로 안내함',
  catchPlan: '계획에 열린 항목 {count}개가 남아 계속 진행함',
  catchWait: '깨울 장치 없는 대기를 표시함',
  planEmptyTitle: '아직 계획 없음',
  planEmptyDescription: 'OMH 워크플로가 시작되거나 할 일 체크리스트가 만들어지면 표시됩니다.',
  planNativeTitle: 'Hermes 할 일에 있음',
  planWaiting: '{count}개 대기',
  planSkipped: '({count}개 건너뜀)',
  planNoteSkipped: '↳ {reason}',
  planNoteWaiting: '⏳ {reason}',
  planNoteUnchanged: '{age} 동안 변화 없음',
  planFoldDone: '✓ {count}개 완료',
  planFoldEarlier: '… 이전 작업 {count}개',
  planFoldLater: '… 이후 작업 {count}개',
  untitled: '제목 없음',
  subagentsSummary: '하위 에이전트 {count}개',
  subagentsMore: '+{count}개 더',
  dagDefaultName: '위임',
  dagDone: '완료 {done}/{total}',
  dagPickLabel: '이 세션의 다른 DAG 보기',
  dagPickOption: '{name} · {state} · 노드 {count}개',
  dagPickLatest: ' · 최신',
  dagStateCount: '{count} {state}',
  dagUnchecked: '핸드오프 {count}개 확인 안 됨',
  graphRuntimeName: '런타임 그래프',
  graphMore: '+{count}개 더',
  graphWaitingOn: '{nodes} 대기 중',
  graphSinceOutput: '새 출력 후 {age}',
  statusPlan: '계획 {done}/{total}',
  detailPlan: '계획 {title} {done}/{total}',
  detailPlanFinished: '계획 {title} 완료',
  detailPlanNative: 'Hermes 할 일의 계획',
  spinnerLabel: '실행 중',
  rowTools: '도구 {count}개',
  rowTurn: '턴 {count}',
  rowTurnTools: '{turn} ({tools})',
  rowTokens: '{count} 토큰',
  rowTokensPerSecond: '초당 {count} 토큰',
  rowCache: '캐시 {percent}%',
  rowContext: '컨텍스트 {percent}%',
  rowFallback: '대체 경로 {count}회',
  wordRunning: '실행 중',
  wordStuck: '멈춤',
  wordBlocked: '막힘',
  wordStale: '오래됨',
  wordWaiting: '대기',
  wordInterrupted: '중단됨',
  wordFailed: '실패',
  wordDone: '완료',
  wordCompleted: '완료',
  wordArchived: '보관됨',
  wordSkipped: '건너뜀',
  wordPlanned: '계획됨',
  wordQueued: '대기열',
  wordDispatched: '배정됨',
  wordUnknown: '알 수 없음',
  wordReview: '검토',
  wordTodo: '할 일',
  wordTriage: '분류',
  wordScheduled: '예약됨',
  wordReady: '준비됨',
  wordPending: '대기',
  wordCapabilitySnapshotInvalid: '기능 스냅샷 오류',
  wordOwnerProfileRenamed: '담당 프로필 이름 바뀜',
  wordRouteUnresolved: '경로 미확정',
  wordModalityUnknown: '입출력 형식 모름',
  wordModalityUnsupported: '입출력 형식 미지원',
  wordModalityTransformationUnobserved: '형식 변환 미확인',
  wordExecutorNotReady: '실행기 준비 안 됨',
  wordUnsupportedForLocalDispatch: '로컬 실행 미지원',
  wordWorktreeFailed: '워크트리 실패',
  wordNotSelected: '선택 안 됨',
  wordModelChoiceRequired: '모델 선택 필요',
  wordPreparedNotObserved: '준비됨, 실행 미확인',
  wordAwaitingInput: '입력 대기',
  wordPermissionBlocked: '권한 막힘',
  wordAccountLimit: '계정 한도',
  wordDataMissing: '데이터 없음',
  wordProgressStalled: '진행 멈춤',
  reasonNoNewOutput: '새 출력 없음',
  reasonPromptAtEnd: '끝에 입력 요청',
  reasonRepeatedError: '같은 오류 반복: {detail}',
  reasonAccountLimit: '계정 한도: {detail}',
  reasonPermissionBlocked: '권한 막힘: {detail}',
  reasonDataMissing: '데이터 없음: {detail}',
  costActual: '실제',
  costEstimated: '추정',
  costIncluded: '포함',
  costUnknown: '모름',
  costEstimatedFromListPrice: '정가 기준 추정',
  costReportedByGateway: '게이트웨이 보고',
  routeUnassigned: '미배정',
  dgTokens: '토큰',
  dgTokensSub: '↑{prompt} ↓{out}',
  dgCacheHit: '캐시 적중',
  dgCacheHitSub: '{read} / {prompt}',
  dgCost: '비용',
  dgCostSub: '{priced}/{total} 과금',
  dgCostNone: '아직 사용량 없음',
  dgNodeTime: '노드 시간',
  dgNodeTimeSub: '{count}/{total} 기록',
  dgWaitsOn: '레인 {count}개 대기 중',
  dgAfter: '← {nodes}',
  dgClose: '닫기',
  dgLayer: '{count}층',
  dgOutsideDag: 'DAG 외부',
  dgTimeline: '타임라인',
  dgGraph: '그래프',
  dgStartedAt: '시작',
  dgEndedAt: '종료',
  dgNow: '지금',
  dgLayerShort: 'L{count}',
  dgOutsideShort: '외부',
  dgAtOnce: '동시 {count}개',
  dgAtOnceRange: '동시 {low}–{high}개',
  dgAtOnceLegend: '동시 실행',
  dgIdleLabel: '유휴',
  dgPeakLabel: '최대',
  dgGapLabel: '표시된 노드 실행 없음',
  dgPartialTip: '표시되고 시간이 기록된 노드로만 그렸습니다. 숨겨졌거나 시간이 없는 노드가 빈 구간에 실행됐을 수 있습니다',
  dgWaitLabel: '상위 대기',
  dgMoreLanes: '외 {count}개',
  dgNotStarted: '모델 ? (시작 전)',
  dgNotStartedTip: '아직 이 노드를 시작한 자식이 없어 Hermes가 모델을 기록하지 않았습니다',
  dgModelTip: '자식 세션에 기록된 모델',
  dgElapsed: '경과',
  dgOutput: '출력',
  dgUnpriced: '미과금',
  dgCacheRead: '캐시 읽기',
  dgInput: '캐시 미사용 입력',
  dgCacheWrite: '캐시 쓰기',
  dgUsageTip: '비율은 프롬프트 토큰(캐시 미사용 입력 + 캐시 읽기 + 캐시 쓰기) 기준이며, 출력은 따로 표시합니다',
  dgDependsOn: '선행 노드',
  dgBlocks: '다음 노드 · 하위 {count}개 대기',
  dgRepair: '복구',
  dgExtend: '확장',
  dgSession: '세션 {tail}',
  dgStats: '통계',
  dgModels: '모델 {count}개',
  dgByModel: '모델별',
  dgNodes: '노드',
  dgModelRowTip: '클릭하면 그래프에서 이 모델의 노드를 강조합니다',
  dgCriticalPath: '크리티컬 패스',
  dgBottlenecks: '병목',
  dgBlocksTitle: '{title} (후속 {count}개 대기)',
  dgHighlight: '강조',
  dgClearHighlight: '강조 해제',
  dgNote: '비용은 Hermes가 과금한 것만 집계하며, 과금되지 않은 토큰은 토큰으로 남습니다. 캐시 적중 = 캐시 읽기 ÷ 프롬프트 토큰.',
  sectionUsage: '사용량',
  ubCalls: '호출 {count}회',
  ubContext: '컨텍스트',
  ubContextSub: '{max} 중 {used}',
  ubSpeed: 'TPS',
  ubSpeedSub: '호출 평균 {latency}',
  ubTtft: 'TTFT',
  ubTtftAvg: '평균 {avg} · {count}턴',
  ubFree: '남은 창',
  ubScope: '집계 범위',
  ubMain: '메인',
  ubWithSubs: '+ 서브에이전트 ({count})',
  ubParts: '프롬프트 구성',
  ubPartsPending: '다음 턴 이후',
  ubSourceGateway: '실시간',
  ubSourceRecorded: '기록',
  ubSourceStream: '스트림',
  ubNote: 'TTFT는 전송부터 마지막 턴의 첫 스트리밍 토큰까지의 시간으로, 이 창에서 관측한 값입니다. 첫 토큰 전의 도구 시간도 포함됩니다. 비용은 Hermes가 과금한 것만 집계합니다. 실시간: 게이트웨이 카운터 · 기록: Hermes가 이 채팅에 저장한 값 · 스트림: 상태 표시줄 피드.',
  ubEmpty: '이 채팅에 기록된 사용량이 아직 없습니다',
  ubNoChat: '채팅을 열면 사용량이 표시됩니다',
  sectionAgents: '에이전트',
  agentsEmpty: '이 세션에 하위 에이전트나 경로가 없습니다',
  agentsScope: '에이전트 범위',
  agentsThisChat: '이 세션',
  agentsAllChats: '모든 세션',
  agentsAllEmpty: '어느 세션에도 하위 에이전트가 없습니다',
  agentsAllPending: '모든 세션을 읽는 중…',
  agentsAllUnavailable: '사용할 수 없음: OMH 백엔드가 모든 세션에 대해 응답하지 않았습니다',
  agentsInThisChat: '이 세션',
  agentsInChat: '{chat}',
  agentsInOtherChat: '다른 세션',
  agentsInDag: '하위 에이전트 {count}개가 위 DAG에 표시됨',
  agentsInDagDescription: 'DAG 밖의 하위 에이전트와 OMH 경로가 여기에 표시됩니다.',
  catchesEmpty: '이 세션에서 잡아낸 실수가 없습니다',
  planNativeHeld: '단계는 입력창 위 Hermes 할 일에 있습니다',
  dagEmptyTitle: '이 세션에 DAG 없음',
  dagEmptyDescription: '위임된 워크플로의 그래프가 여기에 표시됩니다.',
  dagEmptyRuns: '이전 실행은 메뉴에 있습니다.',
  dagCountsOnly: '노드 {total}개, {layers}층: 여기 그리기에는 너무 많습니다',
  sectionPending: '읽는 중…',
  sectionUnavailable: '사용할 수 없음: OMH 백엔드가 응답하지 않았습니다',
  foldToggle: '접기 또는 펼치기',
  dgLayerFold: '{layer}층 · 노드 {count}개',
  dgLayerTip: '클릭하면 이 층을 접거나 펼칩니다',
  dgView: '보기',
  dgViewLabel: 'DAG 보기 옵션',
  dgFoldMode: '층',
  dgFoldAuto: '자동',
  dgFoldActive: '집중',
  dgFoldOpen: '모두 펼치기',
  dgFoldClosed: '모두 접기',
  dgFoldAutoTip: '끝난 층과 먼 층 접기',
  dgFoldActiveTip: '실행 중인 층과 그 앞뒤 층만 펼치기',
  dgFoldOpenTip: '모든 층 펼치기',
  dgFoldClosedTip: '실행 중이거나 돌아온 작업만 남기고 모두 접기',
  dgShowLabel: '표시',
  dgShowFigures: '수치',
  dgShowStats: '통계',
  dgShowImplied: '생략 간선',
  dgShowCompact: '간단한 카드',
  brandName: 'oh-my-hermes',
  tipBoard: '칸반 보드',
  tipQueued: '대기',
  tipRunning: '실행 중',
  tipBlocked: '막힘',
  tipTools: '도구 호출',
  tipOpenCalls: '진행 중',
  tipOldest: '가장 오래된 호출',
  tipState: '상태',
  figTokens: '토큰',
  figCache: '캐시',
  figNodeTime: '노드 시간',
  figNodes: '노드 {count}개',
  wordParked: '보류',
  pgTitle: 'DAG',
  pgSummary: '진행 중 {live} · 목록 {total}',
  rvSince: '{time} 이후',
  rvMore: '외 {count}개',
  rvAttempt: '{number}차 시도',
  rvResult: '{step} · {state}',
  rvDependency: '{step} {state} · 후속 단계 {next} 대기 중',
  rvCheck: '{step} 보류 · 재개 기준 시각 {time}',
  rvPaused: '실행 일시 중지',
  rvCancelled: '실행 취소됨',
  rvUnavailable: '실행 상태를 확인할 수 없습니다',
  rvPassed: '작업 완료 · 검증 통과',
  rvReported: '작업 완료 · OMH가 모든 기준을 직접 확인하지는 않았습니다',
  rvUnverified: '작업 완료 · 검증 미완료',
  rvUnmet: '작업 완료 · 미충족 기준: {criterion}',
  rvUnobserved: '작업 완료 · 검증 기록 없음: {criterion}',
  rvHeld: '보류 중',
  rvReturned: '결과 도착',
  rvCancelledStep: '취소됨',
  pgLive: '진행 중',
  pgEarlier: '이전',
  pgEmptyTitle: '아직 DAG 실행 없음',
  pgEmptyDescription: '어느 세션에서든 시작한 dag-ulw 실행이 여기에 나열됩니다.',
  pgTruncated: '목록이 한도에서 잘렸습니다. 더 오래된 실행은 표시되지 않습니다.',
  pgAgo: '{time} 전',
  pgRunUnreadable: '이 실행을 표시할 수 없습니다',
  pgNoNodes: '이 실행에는 그릴 노드가 없습니다.',
  pgGoal: '목표',
  pgVerdict: '판정',
  pgVerdictVerified: '검증됨',
  pgVerdictReported: '보고됨',
  pgVerdictUnverified: '검증 안 됨',
  pgVerdictVerifyFailed: '검증 실패',
  rrInspect: "단계 살펴보기",
  rrFollowing: "후속 단계",
  rrRouting: "실행 정보",
  rrSeen: "{time} 확인",
  rrStale: "새로고침 실패 · 마지막 확인 결과",
  rrProgress: "기준 {total}개 중 {done}개 충족 (관찰 {observed}, 보고 {reported})",
  rrList: "단계",
  rrStage: "단계 상세",
  rrGap: "더 이상 이 실행에 없는 단계입니다.",
  rrExpand: "DAG에서 보기",
  rrRelated: "{name} · 이 단계를 기다리는 후속 단계 {count}개",
  rrHold: "{name} · 보류 중",
  rrNode: "{step} · {state}",
  pgCriteria: '기준',
  pgCriterionObserved: '충족 (관찰됨)',
  pgCriterionReported: '충족 (보고됨)',
  pgCriterionUnmet: '미충족',
  pgCriterionUnobserved: '관찰 안 됨',
  pgCriterionOpen: '판정 전',
  pgSuperseded: '대체된 노드 {count}개는 그리지 않습니다',
  pgNodeHint: '노드를 고르면 시도, 핸드오프, 링크를 볼 수 있습니다.',
  pgRole: '역할',
  pgModel: '모델',
  pgProvider: '제공자',
  pgRoute: '경로',
  pgAttempts: '시도',
  pgAttemptNone: '아직 넘기지 않았습니다.',
  pgAttemptOpen: '진행 중',
  pgParked: '보류',
  pgParkHandle: '대기 대상',
  pgParkWake: '깨울 시각',
  pgParkAsked: '요청한 깨울 시각',
  pgParksLeft: '남은 보류 횟수',
  pgHandoff: '핸드오프',
  pgHandoffAbsent: '표시할 핸드오프가 없습니다. 아직 쓰지 않았거나, 이 실행의 핸드오프가 다른 머신에 있습니다.',
  pgHandoffCut: '잘림: 핸드오프가 표시된 부분보다 깁니다.',
  pgHandoffEmpty: '핸드오프가 비어 있습니다.',
  pgLinks: '풀 리퀘스트',
  pgOpenChild: '자식 세션 열기',
  pgOpenChildFailed: '자식 세션을 열지 못했습니다: {message}',
  pgOpenPage: 'DAG 페이지에서 열기',
  pgBadgeTip: 'DAG {title} · {state}: DAG 페이지에서 열기',
}

export const ZH = {
  pgOriginal: '打开原始会话',
  pgOriginalFailed: '原始会话未能打开：{message}',
  pgMissingRun: '列表中已找不到该运行。请选择其他运行或刷新。',
  pgChangedRun: '运行已变更。请重新选择。',
  machineLabel: '设备',
  machineOwnerPending: '当前对话的所属设备和配置档案尚未确定，正在等待。',
  machineProfileLabel: '配置档案',
  machineRefresh: '刷新设备',
  machineCurrent: '当前应用范围',
  machinePending: '正在加载设备…',
  machineConnected: '已连接',
  machineDisconnected: '已断开',
  machineOnDemand: '按需连接',
  machineUnknown: '状态未知',
  machineRemovedStatus: '已移除',
  machineUpdateRegistry: '请更新 Hermes Desktop 以选择已保存的设备。目前仅显示当前应用范围。',
  machineUpdateScope: '请更新 Hermes Desktop：此版本无法将插件 REST 定向至所选设备。目前仅显示当前应用范围。',
  machineRemoved: '所选设备已移除。请选择其他已保存的设备。',
  machineProfilesUnavailable: '无法获取此设备的配置档案。请在 Hermes 中连接后刷新。',
  machineRegistryError: '设备列表不可用：{message}。请刷新重试。',
  brand: "OMH",
  stateIdle: "空闲",
  stateActive: "活跃",
  stateRunning: "{count} 运行中",
  stateBlocked: "{count} 阻塞",
  stateFailed: "{count} 失败",
  stateDone: "{count} 完成",
  stateGateway: "gateway {state}",
  gatewayConnecting: "连接中",
  gatewayClosed: "已关闭",
  gatewayError: "出错",
  gatewayOffline: "离线",
  stateReaderError: "reader 出错",
  stateUnavailable: "不可用",
  scopeSession: "本会话",
  scopeAll: "全部会话",
  noticeBackend: "OMH 后端：{message}",
  chipRepeat: "🔁 ×{count}",
  chipRepeatCycle: "cycle-of-{period}",
  chipRepeatBlocked: "已拦截",
  chipRepeatApproval: "待批准",
  chipBoard: "board {detail}",
  chipBoardIdle: "board 空闲",
  chipDispatcher: "无 board dispatcher",
  chipTools: "⚙ {count} · {elapsed}",
  chipYolo: "yolo 已开",
  chipShot: "parallel shot ×{count}",
  chipShotAgo: "parallel shot ×{count}（{age}前）",
  sectionCatches: "CATCHES",
  sectionPlan: "PLAN",
  sectionDag: "DAG",
  catchLoop: "已拦循环：同一调用 ×{laps}",
  catchCycle: "已拦循环：{period} 个调用 ×{laps}",
  catchReread: "重读 → 第 {offset} 行",
  catchPlan: "继续推进：剩 {count} 项",
  catchWait: "等待未设唤醒",
  planEmptyTitle: "还没有计划",
  planEmptyDescription: "OMH 工作流启动或创建待办清单后会显示在这里。",
  planNativeTitle: "在 Hermes todos 里",
  planWaiting: "{count} 等待中",
  planSkipped: "（跳过 {count}）",
  planNoteSkipped: "↳ {reason}",
  planNoteWaiting: "⏳ {reason}",
  planNoteUnchanged: "{age}未更新",
  planFoldDone: "✓ 已完成 {count} 项",
  planFoldEarlier: "… 前面还有 {count} 项",
  planFoldLater: "… 后面还有 {count} 项",
  untitled: "未命名",
  subagentsSummary: "{count} 个 subagent",
  subagentsMore: "另有 {count} 个",
  dagDefaultName: "delegation",
  dagDone: "完成 {done}/{total}",
  dagPickLabel: "查看本会话的其他 DAG",
  dagPickOption: "{name} · {state} · {count} 个 node",
  dagPickLatest: " · 最新",
  dagStateCount: "{count} {state}",
  dagUnchecked: "{count} 个 handoff 未核对",
  graphRuntimeName: "runtime graph",
  graphMore: "另有 {count} 个",
  graphWaitingOn: "等待 {nodes}",
  graphSinceOutput: "{age}没有新输出",
  statusPlan: "plan {done}/{total}",
  detailPlan: "plan {title} {done}/{total}",
  detailPlanFinished: "plan {title} 已完成",
  detailPlanNative: "plan 在 Hermes todos 里",
  spinnerLabel: "运行中",
  rowTools: "{count} 个工具",
  rowTurn: "turn {count}",
  rowTurnTools: "{turn}（{tools}）",
  rowTokens: "{count} tok",
  rowTokensPerSecond: "{count} tok/s",
  rowCache: "cache {percent}%",
  rowContext: "ctx {percent}%",
  rowFallback: "fallback:{count}",
  wordRunning: "运行中",
  wordStuck: "卡住",
  wordBlocked: "阻塞",
  wordStale: "过期",
  wordWaiting: "等待中",
  wordInterrupted: "已中断",
  wordFailed: "失败",
  wordDone: "完成",
  wordCompleted: "已完成",
  wordArchived: "已归档",
  wordSkipped: "已跳过",
  wordPlanned: "已规划",
  wordQueued: "排队中",
  wordDispatched: "已派发",
  wordUnknown: "未知",
  wordReview: "待审",
  wordTodo: "待办",
  wordTriage: "待分诊",
  wordScheduled: "已排期",
  wordReady: "就绪",
  wordPending: "待开始",
  wordCapabilitySnapshotInvalid: "capability snapshot 无效",
  wordOwnerProfileRenamed: "所属 profile 已改名",
  wordRouteUnresolved: "route 未解析",
  wordModalityUnknown: "模态未知",
  wordModalityUnsupported: "模态不支持",
  wordModalityTransformationUnobserved: "未观测到模态转换",
  wordExecutorNotReady: "executor 未就绪",
  wordUnsupportedForLocalDispatch: "不支持本地派发",
  wordWorktreeFailed: "worktree 失败",
  wordNotSelected: "未选择",
  wordModelChoiceRequired: "需要选择模型",
  wordPreparedNotObserved: "prepared not observed",
  wordAwaitingInput: "等待输入",
  wordPermissionBlocked: "权限受阻",
  wordAccountLimit: "账户额度受限",
  wordDataMissing: "缺少数据",
  wordProgressStalled: "进度停滞",
  reasonNoNewOutput: "没有新输出",
  reasonPromptAtEnd: "停在 prompt",
  reasonRepeatedError: "重复报错：{detail}",
  reasonAccountLimit: "账户额度：{detail}",
  reasonPermissionBlocked: "权限受阻：{detail}",
  reasonDataMissing: "缺少数据：{detail}",
  costActual: "实际",
  costEstimated: "估算",
  costIncluded: "套餐内",
  costUnknown: "未知",
  costEstimatedFromListPrice: "按标价估算",
  costReportedByGateway: "gateway 上报",
  routeUnassigned: "未分配",
  dgTokens: "Tokens",
  dgTokensSub: "↑{prompt} ↓{out}",
  dgCacheHit: "Cache 命中",
  dgCacheHitSub: "{read} / {prompt}",
  dgCost: "成本",
  dgCostSub: "{priced}/{total} 已定价",
  dgCostNone: "还没有用量",
  dgNodeTime: "Node 耗时",
  dgNodeTimeSub: "{count}/{total} 已计时",
  dgWaitsOn: "等待 {count} 个 node",
  dgAfter: "← {nodes}",
  dgClose: "关闭",
  dgLayer: "layer {count}",
  dgOutsideDag: "DAG 外",
  dgTimeline: "时间轴",
  dgGraph: "节点图",
  dgStartedAt: "开始",
  dgEndedAt: "结束",
  dgNow: "现在",
  dgLayerShort: "L{count}",
  dgOutsideShort: "外",
  dgAtOnce: "同时 {count} 个",
  dgAtOnceRange: "同时 {low}–{high} 个",
  dgAtOnceLegend: "同时在跑",
  dgIdleLabel: "空闲",
  dgPeakLabel: "峰值",
  dgGapLabel: "无可见 node 运行",
  dgPartialTip: "只按显示且有计时的 node 绘制：隐藏或未计时的 node 可能在空档里运行过",
  dgWaitLabel: "等上游",
  dgMoreLanes: "还有 {count} 个",
  dgNotStarted: "model ?（未开始）",
  dgNotStartedTip: "还没有子会话启动这个 node；Hermes 尚未记录 model",
  dgModelTip: "子会话记录的 model",
  dgElapsed: "耗时",
  dgOutput: "输出",
  dgUnpriced: "未定价",
  dgCacheRead: "Cache 读取",
  dgInput: "未缓存输入",
  dgCacheWrite: "Cache 写入",
  dgUsageTip: "百分比以 prompt token（未缓存输入 + cache 读取 + cache 写入）为分母；输出单列",
  dgDependsOn: "依赖",
  dgBlocks: "下游 · {count} 个",
  dgRepair: "repair",
  dgExtend: "extend",
  dgSession: "session {tail}",
  dgStats: "统计",
  dgModels: "{count} 个 model",
  dgByModel: "按 model",
  dgNodes: "#",
  dgModelRowTip: "点击在图中高亮这个 model 的 node",
  dgCriticalPath: "关键路径",
  dgBottlenecks: "瓶颈",
  dgBlocksTitle: "{title}（阻塞 {count} 个）",
  dgHighlight: "高亮",
  dgClearHighlight: "取消高亮",
  dgNote: "成本只算 Hermes 定过价的部分，未定价的 token 不折算。Cache 命中 = cache 读取 ÷ prompt token。",
  sectionUsage: "USAGE",
  ubCalls: "{count} 次调用",
  ubContext: "Context",
  ubContextSub: "{used} / {max}",
  ubSpeed: "TPS",
  ubSpeedSub: "平均调用 {latency}",
  ubTtft: "TTFT",
  ubTtftAvg: "平均 {avg} · {count} 轮",
  ubFree: "剩余窗口",
  ubScope: "用量范围",
  ubMain: "Main",
  ubWithSubs: "+ subagent（{count}）",
  ubParts: "Prompt 构成",
  ubPartsPending: "下一轮后显示",
  ubSourceGateway: "live",
  ubSourceRecorded: "recorded",
  ubSourceStream: "stream",
  ubNote: "TTFT 是从发送到上一轮第一个流式 token 的时间，以本窗口所见为准；首个 token 之前的工具时间也算在内。成本只算 Hermes 定过价的部分。live：网关的计数器 · recorded：Hermes 为此对话保存的值 · stream：状态栏的数据流。",
  ubEmpty: "本对话还没有记录",
  ubNoChat: "打开一个对话查看用量",
  sectionAgents: "AGENTS",
  agentsEmpty: "本会话没有 subagent 或 route",
  agentsScope: "AGENTS 范围",
  agentsThisChat: "本会话",
  agentsAllChats: "全部会话",
  agentsAllEmpty: "所有会话都没有 subagent",
  agentsAllPending: "正在读取全部会话…",
  agentsAllUnavailable: "不可用：OMH 后端没有为全部会话响应",
  agentsInThisChat: "在本会话",
  agentsInChat: "在 {chat}",
  agentsInOtherChat: "在另一个会话",
  agentsInDag: "{count} 个 subagent 已在上方 DAG 显示",
  agentsInDagDescription: "DAG 之外的 subagent 和 OMH route 会显示在这里。",
  catchesEmpty: "本会话没有拦截记录",
  planNativeHeld: "步骤在输入框上方的 Hermes todos 里",
  dagEmptyTitle: "本会话没有 DAG",
  dagEmptyDescription: "委派工作流会在这里画出它的图。",
  dagEmptyRuns: "更早的运行在菜单里。",
  dagCountsOnly: "{total} 个 node，分 {layers} 个 layer：太多，这里画不下",
  sectionPending: "读取中…",
  sectionUnavailable: "不可用：OMH 后端没有响应",
  foldToggle: "折叠或展开",
  dgLayerFold: "layer {layer} · {count} 个 node",
  dgLayerTip: "点击折叠或展开这个 layer",
  dgView: "视图",
  dgViewLabel: "DAG 视图选项",
  dgFoldMode: "Layers",
  dgFoldAuto: "自动",
  dgFoldActive: "聚焦",
  dgFoldOpen: "全部展开",
  dgFoldClosed: "全部折叠",
  dgFoldAutoTip: "折叠已完成和较远的 layer",
  dgFoldActiveTip: "展开运行中的 layer 及其前后各一个",
  dgFoldOpenTip: "展开所有 layer",
  dgFoldClosedTip: "除运行中和已返回的工作外，折叠所有 layer",
  dgShowLabel: "显示",
  dgShowFigures: "数字",
  dgShowStats: "统计",
  dgShowImplied: "隐含边",
  dgShowCompact: "紧凑卡片",
  brandName: "oh-my-hermes",
  tipBoard: "Kanban board",
  tipQueued: "排队",
  tipRunning: "运行中",
  tipBlocked: "阻塞",
  tipTools: "工具调用",
  tipOpenCalls: "进行中",
  tipOldest: "最久一个",
  tipState: "状态",
  figTokens: "token",
  figCache: "cache",
  figNodeTime: "node 耗时",
  figNodes: "{count} 个 node",
  wordParked: "挂起",
  pgTitle: "DAG",
  pgSummary: "进行中 {live} · 共列出 {total}",
  rvSince: '自 {time} 起',
  rvMore: '另有 {count} 项',
  rvAttempt: '第 {number} 次尝试',
  rvResult: '{step} · {state}',
  rvDependency: '{step} {state}，后续步骤 {next} 正在等待。',
  rvCheck: '{step} 已挂起，唤醒时间为 {time}。',
  rvPaused: '运行已暂停',
  rvCancelled: '运行已取消',
  rvUnavailable: '无法获取运行状态',
  rvPassed: '工作已完成，验证通过。',
  rvReported: '工作已完成。OMH 并未亲自确认每一项标准。',
  rvUnverified: '工作已完成，验证尚未完成。',
  rvUnmet: '工作已完成，未达标：{criterion}',
  rvUnobserved: '工作已完成，缺少验证记录：{criterion}',
  rvHeld: '暂缓',
  rvReturned: '已返回',
  rvCancelledStep: '已取消',
  pgLive: "进行中",
  pgEarlier: "更早",
  pgEmptyTitle: "还没有 DAG 运行",
  pgEmptyDescription: "任何会话里启动的 dag-ulw 运行都会列在这里。",
  pgTruncated: "列表已到上限：更早的运行没有显示。",
  pgAgo: "{time} 前",
  pgRunUnreadable: "无法显示这次运行",
  pgNoNodes: "这次运行没有可画的 node。",
  pgGoal: "目标",
  pgVerdict: "判定",
  pgVerdictVerified: "已验证",
  pgVerdictReported: "已报告",
  pgVerdictUnverified: "未验证",
  pgVerdictVerifyFailed: "验证失败",
  rrInspect: "查看步骤",
  rrFollowing: "后续步骤",
  rrRouting: "执行详情",
  rrSeen: "{time} 观测",
  rrStale: "刷新失败 · 显示上次结果",
  rrProgress: "已满足 {done}/{total} 项标准（已观察 {observed}，已报告 {reported}）",
  rrList: "步骤",
  rrStage: "步骤详情",
  rrGap: "此步骤已不在当前运行中。",
  rrExpand: "在 DAG 中查看",
  rrRelated: "{name} · {count} 个步骤直接依赖此步骤",
  rrHold: "{name} · 定时等待",
  rrNode: "{step} · {state}",
  pgCriteria: "标准",
  pgCriterionObserved: '满足（已观察）',
  pgCriterionReported: '满足（已报告）',
  pgCriterionUnmet: "未满足",
  pgCriterionUnobserved: "未观察到",
  pgCriterionOpen: "未判定",
  pgSuperseded: "{count} 个被取代的 node 不画出",
  pgNodeHint: "选一个 node 查看它的尝试、handoff 和链接。",
  pgRole: "角色",
  pgModel: "model",
  pgProvider: "provider",
  pgRoute: "route",
  pgAttempts: "尝试",
  pgAttemptNone: "还没有派出。",
  pgAttemptOpen: "进行中",
  pgParked: "挂起",
  pgParkHandle: "等待",
  pgParkWake: "唤醒时间",
  pgParkAsked: "请求的唤醒时间",
  pgParksLeft: "剩余挂起次数",
  pgHandoff: "handoff",
  pgHandoffAbsent: "没有可显示的 handoff：还没有写出，或这次运行的 handoff 在另一台机器上。",
  pgHandoffCut: "已截断：handoff 比显示的部分更长。",
  pgHandoffEmpty: "handoff 是空的。",
  pgLinks: "Pull request",
  pgOpenChild: "打开子会话",
  pgOpenChildFailed: "子会话未能打开：{message}",
  pgOpenPage: "在 DAG 页面打开",
  pgBadgeTip: "DAG {title} · {state}：在 DAG 页面打开",
}

// The redesigned shell's wording (Hermes Desktop's DESIGN.md terminology: the classic shell says Sessions, the
// redesign says Chats). Only the strings whose words differ; the host merges this over the tables above in that
// shell and reads them verbatim in the classic one. The app ships no Korean, so Korean has no layer of its own.
export const REDESIGN_WORDING = {
  en: {
    scopeSession: 'this chat',
    scopeAll: 'all chats',
    sectionUsage: 'Usage',
    sectionCatches: 'Caught',
    sectionPlan: 'Plan',
    sectionAgents: 'Agents',
    planNoteWaiting: '{reason}',
    pgSummary: '{live} live, {total} listed',
    dagPickLabel: 'Show another DAG of this chat',
    dgModelTip: "model recorded for the child's chat",
    dgSession: 'chat {tail}',
    agentsEmpty: 'No subagents or routes in this chat',
    agentsThisChat: 'This chat',
    agentsAllChats: 'All chats',
    agentsAllEmpty: 'No subagents in any chat',
    agentsAllPending: 'Reading every chat…',
    agentsAllUnavailable: 'Not available: the OMH backend did not answer for every chat',
    agentsInThisChat: 'in this chat',
    agentsInOtherChat: 'in another chat',
    catchesEmpty: 'Nothing caught in this chat',
    dagEmptyTitle: 'No DAG in this chat',
    pgEmptyDescription: 'A dag-ulw run started in any chat is listed here.',
    pgOriginal: 'Open original chat',
    pgOriginalFailed: 'The original chat did not open: {message}',
    pgOpenChild: 'Open child chat',
    pgOpenChildFailed: 'The child chat did not open: {message}'
  },
  zh: {
    scopeSession: "本对话",
    scopeAll: "全部对话",
    dagPickLabel: "查看本对话的其他 DAG",
    dgNotStartedTip: "还没有子对话启动这个 node；Hermes 尚未记录 model",
    dgModelTip: "子对话记录的 model",
    dgSession: "chat {tail}",
    agentsEmpty: "本对话没有 subagent 或 route",
    agentsThisChat: "本对话",
    agentsAllChats: "全部对话",
    agentsAllEmpty: "所有对话都没有 subagent",
    agentsAllPending: "正在读取全部对话…",
    agentsAllUnavailable: "不可用：OMH 后端没有为全部对话响应",
    agentsInThisChat: "在本对话",
    agentsInOtherChat: "在另一个对话",
    catchesEmpty: "本对话没有拦截记录",
    dagEmptyTitle: "本对话没有 DAG",
    pgEmptyDescription: "任何对话里启动的 dag-ulw 运行都会列在这里。",
    pgOriginal: "打开原始对话",
    pgOriginalFailed: "原始对话未能打开：{message}",
    pgOpenChild: "打开子对话",
    pgOpenChildFailed: "子对话未能打开：{message}"
  }
}

const TABLES = { en: EN, ko: KO, zh: ZH }

function fill(template, vars) {
  return String(template).replace(/\{(\w+)\}/g, function (whole, name) {
    return vars && own(vars, name) ? String(vars[name]) : whole
  })
}

function renderMessage(table, key, vars) {
  if (!own(table, key)) return null
  const value = table[key]
  if (typeof value === 'function') return value(vars || {})
  return typeof value === 'string' ? fill(value, vars) : null
}

// One locale's word for `key`, English where that locale has none, the key
// itself where neither has it.
export function translate(locale, key, vars) {
  const table = own(TABLES, locale) ? TABLES[locale] : EN
  const answer = renderMessage(table, key, vars)
  if (answer !== null) return answer
  const english = renderMessage(EN, key, vars)
  return english === null ? key : english
}

// The app's translator answers a string message as written (filled here)
// and calls a function message with vars; it answers the bare key for a key
// no table has, which falls back to English. A `locale` reads the local
// tables directly, as the pane does on a host without the i18n door.
export function t(key, vars, locale) {
  if (locale) return translate(locale, key, vars)
  if (pluginI18n) {
    const answer = pluginI18n.t(key, vars || {})
    if (typeof answer === 'string' && answer !== key) return fill(answer, vars)
  }
  return translate('en', key, vars)
}

// The mark of the company behind a model, drawn beside a model's name: Claude for `claude-sonnet-5-5`, OpenAI for a
// `gpt-` model. The path data is the Lobe Icons static SVGs' (MIT License, https://github.com/lobehub/lobe-icons), the
// same marks the omher app draws, each path kept whole with its fill rule (`rule`, where
// the source names one; even-odd otherwise, as omher draws them) and drawn in the text's own colour, so a mark has no
// colour of its own in either shell. `tests/test_desktop_half.py` holds the two tables to one another.
export const MODEL_MARKS = {
  claude: { title: 'Claude', rule: 'nonzero', d: [
    'M4.709 15.955l4.72-2.647.08-.23-.08-.128H9.2l-.79-.048-2.698-.073-2.339-.097-2.266-.122-.571-.121L0 11.784l.055-.352.48-.321.686.06 1.52.103 2.278.158 1.652.097 2.449.255h.389l.055-.157-.134-.098-.103-.097-2.358-1.596-2.552-1.688-1.336-.972-.724-.491-.364-.462-.158-1.008.656-.722.881.06.225.061.893.686 1.908 1.476 2.491 1.833.365.304.145-.103.019-.073-.164-.274-1.355-2.446-1.446-2.49-.644-1.032-.17-.619a2.97 2.97 0 01-.104-.729L6.283.134 6.696 0l.996.134.42.364.62 1.414 1.002 2.229 1.555 3.03.456.898.243.832.091.255h.158V9.01l.128-1.706.237-2.095.23-2.695.08-.76.376-.91.747-.492.584.28.48.685-.067.444-.286 1.851-.559 2.903-.364 1.942h.212l.243-.242.985-1.306 1.652-2.064.73-.82.85-.904.547-.431h1.033l.76 1.129-.34 1.166-1.064 1.347-.881 1.142-1.264 1.7-.79 1.36.073.11.188-.02 2.856-.606 1.543-.28 1.841-.315.833.388.091.395-.328.807-1.969.486-2.309.462-3.439.813-.042.03.049.061 1.549.146.662.036h1.622l3.02.225.79.522.474.638-.079.485-1.215.62-1.64-.389-3.829-.91-1.312-.329h-.182v.11l1.093 1.068 2.006 1.81 2.509 2.33.127.578-.322.455-.34-.049-2.205-1.657-.851-.747-1.926-1.62h-.128v.17l.444.649 2.345 3.521.122 1.08-.17.353-.608.213-.668-.122-1.374-1.925-1.415-2.167-1.143-1.943-.14.08-.674 7.254-.316.37-.729.28-.607-.461-.322-.747.322-1.476.389-1.924.315-1.53.286-1.9.17-.632-.012-.042-.14.018-1.434 1.967-2.18 2.945-1.726 1.845-.414.164-.717-.37.067-.662.401-.589 2.388-3.036 1.44-1.882.93-1.086-.006-.158h-.055L4.132 18.56l-1.13.146-.487-.456.061-.746.231-.243 1.908-1.312-.006.006z'
  ] },
  openai: { title: 'OpenAI', d: [
    'M9.205 8.658v-2.26c0-.19.072-.333.238-.428l4.543-2.616c.619-.357 1.356-.523 2.117-.523 2.854 0 4.662 2.212 4.662 4.566 0 .167 0 .357-.024.547l-4.71-2.759a.797.797 0 00-.856 0l-5.97 3.473zm10.609 8.8V12.06c0-.333-.143-.57-.429-.737l-5.97-3.473 1.95-1.118a.433.433 0 01.476 0l4.543 2.617c1.309.76 2.189 2.378 2.189 3.948 0 1.808-1.07 3.473-2.76 4.163zM7.802 12.703l-1.95-1.142c-.167-.095-.239-.238-.239-.428V5.899c0-2.545 1.95-4.472 4.591-4.472 1 0 1.927.333 2.712.928L8.23 5.067c-.285.166-.428.404-.428.737v6.898zM12 15.128l-2.795-1.57v-3.33L12 8.658l2.795 1.57v3.33L12 15.128zm1.796 7.23c-1 0-1.927-.332-2.712-.927l4.686-2.712c.285-.166.428-.404.428-.737v-6.898l1.974 1.142c.167.095.238.238.238.428v5.233c0 2.545-1.974 4.472-4.614 4.472zm-5.637-5.303l-4.544-2.617c-1.308-.761-2.188-2.378-2.188-3.948A4.482 4.482 0 014.21 6.327v5.423c0 .333.143.571.428.738l5.947 3.449-1.95 1.118a.432.432 0 01-.476 0zm-.262 3.9c-2.688 0-4.662-2.021-4.662-4.519 0-.19.024-.38.047-.57l4.686 2.71c.286.167.571.167.856 0l5.97-3.448v2.26c0 .19-.07.333-.237.428l-4.543 2.616c-.619.357-1.356.523-2.117.523zm5.899 2.83a5.947 5.947 0 005.827-4.756C22.287 18.339 24 15.84 24 13.296c0-1.665-.713-3.282-1.998-4.448.119-.5.19-.999.19-1.498 0-3.401-2.759-5.947-5.946-5.947-.642 0-1.26.095-1.88.31A5.962 5.962 0 0010.205 0a5.947 5.947 0 00-5.827 4.757C1.713 5.447 0 7.945 0 10.49c0 1.666.713 3.283 1.998 4.448-.119.5-.19 1-.19 1.499 0 3.401 2.759 5.946 5.946 5.946.642 0 1.26-.095 1.88-.309a5.96 5.96 0 004.162 1.713z'
  ] },
  gemini: { title: 'Gemini', d: [
    'M20.616 10.835a14.147 14.147 0 01-4.45-3.001 14.111 14.111 0 01-3.678-6.452.503.503 0 00-.975 0 14.134 14.134 0 01-3.679 6.452 14.155 14.155 0 01-4.45 3.001c-.65.28-1.318.505-2.002.678a.502.502 0 000 .975c.684.172 1.35.397 2.002.677a14.147 14.147 0 014.45 3.001 14.112 14.112 0 013.679 6.453.502.502 0 00.975 0c.172-.685.397-1.351.677-2.003a14.145 14.145 0 013.001-4.45 14.113 14.113 0 016.453-3.678.503.503 0 000-.975 13.245 13.245 0 01-2.003-.678z',
    'M20.616 10.835a14.147 14.147 0 01-4.45-3.001 14.111 14.111 0 01-3.678-6.452.503.503 0 00-.975 0 14.134 14.134 0 01-3.679 6.452 14.155 14.155 0 01-4.45 3.001c-.65.28-1.318.505-2.002.678a.502.502 0 000 .975c.684.172 1.35.397 2.002.677a14.147 14.147 0 014.45 3.001 14.112 14.112 0 013.679 6.453.502.502 0 00.975 0c.172-.685.397-1.351.677-2.003a14.145 14.145 0 013.001-4.45 14.113 14.113 0 016.453-3.678.503.503 0 000-.975 13.245 13.245 0 01-2.003-.678z',
    'M20.616 10.835a14.147 14.147 0 01-4.45-3.001 14.111 14.111 0 01-3.678-6.452.503.503 0 00-.975 0 14.134 14.134 0 01-3.679 6.452 14.155 14.155 0 01-4.45 3.001c-.65.28-1.318.505-2.002.678a.502.502 0 000 .975c.684.172 1.35.397 2.002.677a14.147 14.147 0 014.45 3.001 14.112 14.112 0 013.679 6.453.502.502 0 00.975 0c.172-.685.397-1.351.677-2.003a14.145 14.145 0 013.001-4.45 14.113 14.113 0 016.453-3.678.503.503 0 000-.975 13.245 13.245 0 01-2.003-.678z',
    'M20.616 10.835a14.147 14.147 0 01-4.45-3.001 14.111 14.111 0 01-3.678-6.452.503.503 0 00-.975 0 14.134 14.134 0 01-3.679 6.452 14.155 14.155 0 01-4.45 3.001c-.65.28-1.318.505-2.002.678a.502.502 0 000 .975c.684.172 1.35.397 2.002.677a14.147 14.147 0 014.45 3.001 14.112 14.112 0 013.679 6.453.502.502 0 00.975 0c.172-.685.397-1.351.677-2.003a14.145 14.145 0 013.001-4.45 14.113 14.113 0 016.453-3.678.503.503 0 000-.975 13.245 13.245 0 01-2.003-.678z'
  ] },
  deepseek: { title: 'DeepSeek', d: [
    'M23.748 4.482c-.254-.124-.364.113-.512.234-.051.039-.094.09-.137.136-.372.397-.806.657-1.373.626-.829-.046-1.537.214-2.163.848-.133-.782-.575-1.248-1.247-1.548-.352-.156-.708-.311-.955-.65-.172-.241-.219-.51-.305-.774-.055-.16-.11-.323-.293-.35-.2-.031-.278.136-.356.276-.313.572-.434 1.202-.422 1.84.027 1.436.633 2.58 1.838 3.393.137.093.172.187.129.323-.082.28-.18.552-.266.833-.055.179-.137.217-.329.14a5.526 5.526 0 01-1.736-1.18c-.857-.828-1.631-1.742-2.597-2.458a11.365 11.365 0 00-.689-.471c-.985-.957.13-1.743.388-1.836.27-.098.093-.432-.779-.428-.872.004-1.67.295-2.687.684a3.055 3.055 0 01-.465.137 9.597 9.597 0 00-2.883-.102c-1.885.21-3.39 1.102-4.497 2.623C.082 8.606-.231 10.684.152 12.85c.403 2.284 1.569 4.175 3.36 5.653 1.858 1.533 3.997 2.284 6.438 2.14 1.482-.085 3.133-.284 4.994-1.86.47.234.962.327 1.78.397.63.059 1.236-.03 1.705-.128.735-.156.684-.837.419-.961-2.155-1.004-1.682-.595-2.113-.926 1.096-1.296 2.746-2.642 3.392-7.003.05-.347.007-.565 0-.845-.004-.17.035-.237.23-.256a4.173 4.173 0 001.545-.475c1.396-.763 1.96-2.015 2.093-3.517.02-.23-.004-.467-.247-.588zM11.581 18c-2.089-1.642-3.102-2.183-3.52-2.16-.392.024-.321.471-.235.763.09.288.207.486.371.739.114.167.192.416-.113.603-.673.416-1.842-.14-1.897-.167-1.361-.802-2.5-1.86-3.301-3.307-.774-1.393-1.224-2.887-1.298-4.482-.02-.386.093-.522.477-.592a4.696 4.696 0 011.529-.039c2.132.312 3.946 1.265 5.468 2.774.868.86 1.525 1.887 2.202 2.891.72 1.066 1.494 2.082 2.48 2.914.348.292.625.514.891.677-.802.09-2.14.11-3.054-.614zm1-6.44a.306.306 0 01.415-.287.302.302 0 01.2.288.306.306 0 01-.31.307.303.303 0 01-.304-.308zm3.11 1.596c-.2.081-.399.151-.59.16a1.245 1.245 0 01-.798-.254c-.274-.23-.47-.358-.552-.758a1.73 1.73 0 01.016-.588c.07-.327-.008-.537-.239-.727-.187-.156-.426-.199-.688-.199a.559.559 0 01-.254-.078c-.11-.054-.2-.19-.114-.358.028-.054.16-.186.192-.21.356-.202.767-.136 1.146.016.352.144.618.408 1.001.782.391.451.462.576.685.914.176.265.336.537.445.848.067.195-.019.354-.25.452z'
  ] },
  grok: { title: 'Grok', d: [
    'M9.27 15.29l7.978-5.897c.391-.29.95-.177 1.137.272.98 2.369.542 5.215-1.41 7.169-1.951 1.954-4.667 2.382-7.149 1.406l-2.711 1.257c3.889 2.661 8.611 2.003 11.562-.953 2.341-2.344 3.066-5.539 2.388-8.42l.006.007c-.983-4.232.242-5.924 2.75-9.383.06-.082.12-.164.179-.248l-3.301 3.305v-.01L9.267 15.292M7.623 16.723c-2.792-2.67-2.31-6.801.071-9.184 1.761-1.763 4.647-2.483 7.166-1.425l2.705-1.25a7.808 7.808 0 00-1.829-1A8.975 8.975 0 005.984 5.83c-2.533 2.536-3.33 6.436-1.962 9.764 1.022 2.487-.653 4.246-2.34 6.022-.599.63-1.199 1.259-1.682 1.925l7.62-6.815'
  ] },
  kimi: { title: 'Kimi', d: [
    'M21.846 0a1.923 1.923 0 110 3.846H20.15a.226.226 0 01-.227-.226V1.923C19.923.861 20.784 0 21.846 0z',
    'M11.065 11.199l7.257-7.2c.137-.136.06-.41-.116-.41H14.3a.164.164 0 00-.117.051l-7.82 7.756c-.122.12-.302.013-.302-.179V3.82c0-.127-.083-.23-.185-.23H3.186c-.103 0-.186.103-.186.23V19.77c0 .128.083.23.186.23h2.69c.103 0 .186-.102.186-.23v-3.25c0-.069.025-.135.069-.178l2.424-2.406a.158.158 0 01.205-.023l6.484 4.772a7.677 7.677 0 003.453 1.283c.108.012.2-.095.2-.23v-3.06c0-.117-.07-.212-.164-.227a5.028 5.028 0 01-2.027-.807l-5.613-4.064c-.117-.078-.132-.279-.028-.381z'
  ] },
  zhipu: { title: 'GLM', rule: 'nonzero', d: [
    'M11.991 23.503a.24.24 0 00-.244.248.24.24 0 00.244.249.24.24 0 00.245-.249.24.24 0 00-.22-.247l-.025-.001zM9.671 5.365a1.697 1.697 0 011.099 2.132l-.071.172-.016.04-.018.054c-.07.16-.104.32-.104.498-.035.71.47 1.279 1.186 1.314h.366c1.309.053 2.338 1.173 2.286 2.523-.052 1.332-1.152 2.38-2.478 2.327h-.174c-.715.018-1.274.64-1.239 1.368 0 .124.018.23.053.337.209.373.54.658.96.8.75.23 1.517-.125 1.9-.782l.018-.035c.402-.64 1.17-.96 1.92-.711.854.284 1.378 1.226 1.099 2.167a1.661 1.661 0 01-2.077 1.102 1.711 1.711 0 01-.907-.711l-.017-.035c-.2-.323-.463-.58-.851-.711l-.056-.018a1.646 1.646 0 00-1.954.746 1.66 1.66 0 01-1.065.764 1.677 1.677 0 01-1.989-1.279c-.209-.906.332-1.83 1.257-2.043a1.51 1.51 0 01.296-.035h.018c.68-.071 1.151-.622 1.116-1.333a1.307 1.307 0 00-.227-.693 2.515 2.515 0 01-.366-1.403 2.39 2.39 0 01.366-1.208c.14-.195.21-.444.227-.693.018-.71-.506-1.261-1.186-1.332l-.07-.018a1.43 1.43 0 01-.299-.07l-.05-.019a1.7 1.7 0 01-1.047-2.114 1.68 1.68 0 012.094-1.101zm-5.575 10.11c.26-.264.639-.367.994-.27.355.096.633.379.728.74.095.362-.007.748-.267 1.013-.402.41-1.053.41-1.455 0a1.062 1.062 0 010-1.482zm14.845-.294c.359-.09.738.024.992.297.254.274.344.665.237 1.025-.107.36-.396.634-.756.718-.551.128-1.1-.22-1.23-.781a1.05 1.05 0 01.757-1.26zm-.064-4.39c.314.32.49.753.49 1.206 0 .452-.176.886-.49 1.206-.315.32-.74.5-1.185.5-.444 0-.87-.18-1.184-.5a1.727 1.727 0 010-2.412 1.654 1.654 0 012.369 0zm-11.243.163c.364.484.447 1.128.218 1.691a1.665 1.665 0 01-2.188.923c-.855-.36-1.26-1.358-.907-2.228a1.68 1.68 0 011.33-1.038c.593-.08 1.183.169 1.547.652zm11.545-4.221c.368 0 .708.2.892.524.184.324.184.724 0 1.048a1.026 1.026 0 01-.892.524c-.568 0-1.03-.47-1.03-1.048 0-.579.462-1.048 1.03-1.048zm-14.358 0c.368 0 .707.2.891.524.184.324.184.724 0 1.048a1.026 1.026 0 01-.891.524c-.569 0-1.03-.47-1.03-1.048 0-.579.461-1.048 1.03-1.048zm10.031-1.475c.925 0 1.675.764 1.675 1.706s-.75 1.705-1.675 1.705-1.674-.763-1.674-1.705c0-.942.75-1.706 1.674-1.706zm-2.626-.684c.362-.082.653-.356.761-.718a1.062 1.062 0 00-.238-1.028 1.017 1.017 0 00-.996-.294c-.547.14-.881.7-.752 1.257.13.558.675.907 1.225.783zm0 16.876c.359-.087.644-.36.75-.72a1.062 1.062 0 00-.237-1.019 1.018 1.018 0 00-.985-.301 1.037 1.037 0 00-.762.717c-.108.361-.017.754.239 1.028.245.263.606.377.953.305l.043-.01zM17.19 3.5a.631.631 0 00.628-.64c0-.355-.279-.64-.628-.64a.631.631 0 00-.628.64c0 .355.28.64.628.64zm-10.38 0a.631.631 0 00.628-.64c0-.355-.28-.64-.628-.64a.631.631 0 00-.628.64c0 .355.279.64.628.64zm-5.182 7.852a.631.631 0 00-.628.64c0 .354.28.639.628.639a.63.63 0 00.627-.606l.001-.034a.62.62 0 00-.628-.64zm5.182 9.13a.631.631 0 00-.628.64c0 .355.279.64.628.64a.631.631 0 00.628-.64c0-.355-.28-.64-.628-.64zm10.38.018a.631.631 0 00-.628.64c0 .355.28.64.628.64a.631.631 0 00.628-.64c0-.355-.279-.64-.628-.64zm5.182-9.148a.631.631 0 00-.628.64c0 .354.279.639.628.639a.631.631 0 00.628-.64c0-.355-.28-.64-.628-.64zm-.384-4.992a.24.24 0 00.244-.249.24.24 0 00-.244-.249.24.24 0 00-.244.249c0 .142.122.249.244.249zM11.991.497a.24.24 0 00.245-.248A.24.24 0 0011.99 0a.24.24 0 00-.244.249c0 .133.108.236.223.247l.021.001zM2.011 6.36a.24.24 0 00.245-.249.24.24 0 00-.244-.249.24.24 0 00-.244.249.24.24 0 00.244.249zm0 11.263a.24.24 0 00-.243.248.24.24 0 00.244.249.24.24 0 00.244-.249.252.252 0 00-.244-.248zm19.995-.018a.24.24 0 00-.245.248.24.24 0 00.245.25.24.24 0 00.244-.25.252.252 0 00-.244-.248z'
  ] },
  qwen: { title: 'Qwen', d: [
    'M19.713 2.825h-5.907c0-.251-.066-.503-.196-.728L12.819.728A1.46 1.46 0 0 0 11.559 0h-1.58c-.52 0-1 .275-1.26.728l-2.42 4.19a1.45 1.45 0 0 0 0 1.453l.791 1.37c.26.448.74.727 1.26.727h11.36c.52 0 1-.275 1.26-.728l.79-1.37a1.45 1.45 0 0 0 0-1.451l-.79-1.37a1.46 1.46 0 0 0-1.26-.728zM.195 9.905l2.951 5.115a1.46 1.46 0 0 0-.531.531l-.791 1.37a1.45 1.45 0 0 0 0 1.452l.79 1.37c.26.448.74.727 1.26.727h4.84c.52 0 1-.275 1.26-.728l.79-1.37a1.45 1.45 0 0 0 0-1.451L5.086 7.083a1.46 1.46 0 0 0-1.26-.728h-1.58c-.52 0-1 .276-1.26.728l-.79 1.37a1.45 1.45 0 0 0 0 1.452m15.888 13.367 2.951-5.115c.217.125.469.196.728.196h1.582c.52 0 1-.275 1.26-.728l.79-1.37a1.45 1.45 0 0 0 0-1.451l-2.42-4.191a1.46 1.46 0 0 0-1.259-.728h-1.582c-.52 0-1 .276-1.259.728l-5.678 9.838a1.45 1.45 0 0 0 0 1.452l.79 1.37c.26.448.74.727 1.26.727h1.582c.52 0 1-.275 1.26-.728z'
  ] },
  mistral: { title: 'Mistral', d: [
    'M3.428 3.4h3.429v3.428H3.428V3.4zm13.714 0h3.43v3.428h-3.43V3.4z',
    'M3.428 6.828h6.857v3.429H3.429V6.828zm10.286 0h6.857v3.429h-6.857V6.828z',
    'M3.428 10.258h17.144v3.428H3.428v-3.428z',
    'M3.428 13.686h3.429v3.428H3.428v-3.428zm6.858 0h3.429v3.428h-3.429v-3.428zm6.856 0h3.43v3.428h-3.43v-3.428z',
    'M0 17.114h10.286v3.429H0v-3.429zm13.714 0H24v3.429H13.714v-3.429z'
  ] },
  meta: { title: 'Llama', d: [
    'M6.897 4h-.024l-.031 2.615h.022c1.715 0 3.046 1.357 5.94 6.246l.175.297.012.02 1.62-2.438-.012-.019a48.763 48.763 0 00-1.098-1.716 28.01 28.01 0 00-1.175-1.629C10.413 4.932 8.812 4 6.896 4z',
    'M6.873 4C4.95 4.01 3.247 5.258 2.02 7.17a4.352 4.352 0 00-.01.017l2.254 1.231.011-.017c.718-1.083 1.61-1.774 2.568-1.785h.021L6.896 4h-.023z',
    'M2.019 7.17l-.011.017C1.2 8.447.598 9.995.274 11.664l-.005.022 2.534.6.004-.022c.27-1.467.786-2.828 1.456-3.845l.011-.017L2.02 7.17z',
    'M2.807 12.264l-2.533-.6-.005.022c-.177.918-.267 1.851-.269 2.786v.023l2.598.233v-.023a12.591 12.591 0 01.21-2.44z',
    'M2.677 15.537a5.462 5.462 0 01-.079-.813v-.022L0 14.468v.024a8.89 8.89 0 00.146 1.652l2.535-.585a4.106 4.106 0 01-.004-.022z',
    'M3.27 16.89c-.284-.31-.484-.756-.589-1.328l-.004-.021-2.535.585.004.021c.192 1.01.568 1.85 1.106 2.487l.014.017 2.018-1.745a2.106 2.106 0 01-.015-.016z',
    'M10.78 9.654c-1.528 2.35-2.454 3.825-2.454 3.825-2.035 3.2-2.739 3.917-3.871 3.917a1.545 1.545 0 01-1.186-.508l-2.017 1.744.014.017C2.01 19.518 3.058 20 4.356 20c1.963 0 3.374-.928 5.884-5.33l1.766-3.13a41.283 41.283 0 00-1.227-1.886z',
    'M13.502 5.946l-.016.016c-.4.43-.786.908-1.16 1.416.378.483.768 1.024 1.175 1.63.48-.743.928-1.345 1.367-1.807l.016-.016-1.382-1.24z',
    'M20.918 5.713C19.853 4.633 18.583 4 17.225 4c-1.432 0-2.637.787-3.723 1.944l-.016.016 1.382 1.24.016-.017c.715-.747 1.408-1.12 2.176-1.12.826 0 1.6.39 2.27 1.075l.015.016 1.589-1.425-.016-.016z',
    'M23.998 14.125c-.06-3.467-1.27-6.566-3.064-8.396l-.016-.016-1.588 1.424.015.016c1.35 1.392 2.277 3.98 2.361 6.971v.023h2.292v-.022z',
    'M23.998 14.15v-.023h-2.292v.022c.004.14.006.282.006.424 0 .815-.121 1.474-.368 1.95l-.011.022 1.708 1.782.013-.02c.62-.96.946-2.293.946-3.91 0-.083 0-.165-.002-.247z',
    'M21.344 16.52l-.011.02c-.214.402-.519.67-.917.787l.778 2.462a3.493 3.493 0 00.438-.182 3.558 3.558 0 001.366-1.218l.044-.065.012-.02-1.71-1.784z',
    'M19.92 17.393c-.262 0-.492-.039-.718-.14l-.798 2.522c.449.153.927.222 1.46.222.492 0 .943-.073 1.352-.215l-.78-2.462c-.167.05-.341.075-.517.073z',
    'M18.323 16.534l-.014-.017-1.836 1.914.016.017c.637.682 1.246 1.105 1.937 1.337l.797-2.52c-.291-.125-.573-.353-.9-.731z',
    'M18.309 16.515c-.55-.642-1.232-1.712-2.303-3.44l-1.396-2.336-.011-.02-1.62 2.438.012.02.989 1.668c.959 1.61 1.74 2.774 2.493 3.585l.016.016 1.834-1.914a2.353 2.353 0 01-.014-.017z'
  ] },
  ollama: { title: 'Ollama', d: [
    'M7.905 1.09c.216.085.411.225.588.41.295.306.544.744.734 1.263.191.522.315 1.1.362 1.68a5.054 5.054 0 012.049-.636l.051-.004c.87-.07 1.73.087 2.48.474.101.053.2.11.297.17.05-.569.172-1.134.36-1.644.19-.52.439-.957.733-1.264a1.67 1.67 0 01.589-.41c.257-.1.53-.118.796-.042.401.114.745.368 1.016.737.248.337.434.769.561 1.287.23.934.27 2.163.115 3.645l.053.04.026.019c.757.576 1.284 1.397 1.563 2.35.435 1.487.216 3.155-.534 4.088l-.018.021.002.003c.417.762.67 1.567.724 2.4l.002.03c.064 1.065-.2 2.137-.814 3.19l-.007.01.01.024c.472 1.157.62 2.322.438 3.486l-.006.039a.651.651 0 01-.747.536.648.648 0 01-.54-.742c.167-1.033.01-2.069-.48-3.123a.643.643 0 01.04-.617l.004-.006c.604-.924.854-1.83.8-2.72-.046-.779-.325-1.544-.8-2.273a.644.644 0 01.18-.886l.009-.006c.243-.159.467-.565.58-1.12a4.229 4.229 0 00-.095-1.974c-.205-.7-.58-1.284-1.105-1.683-.595-.454-1.383-.673-2.38-.61a.653.653 0 01-.632-.371c-.314-.665-.772-1.141-1.343-1.436a3.288 3.288 0 00-1.772-.332c-1.245.099-2.343.801-2.67 1.686a.652.652 0 01-.61.425c-1.067.002-1.893.252-2.497.703-.522.39-.878.935-1.066 1.588a4.07 4.07 0 00-.068 1.886c.112.558.331 1.02.582 1.269l.008.007c.212.207.257.53.109.785-.36.622-.629 1.549-.673 2.44-.05 1.018.186 1.902.719 2.536l.016.019a.643.643 0 01.095.69c-.576 1.236-.753 2.252-.562 3.052a.652.652 0 01-1.269.298c-.243-1.018-.078-2.184.473-3.498l.014-.035-.008-.012a4.339 4.339 0 01-.598-1.309l-.005-.019a5.764 5.764 0 01-.177-1.785c.044-.91.278-1.842.622-2.59l.012-.026-.002-.002c-.293-.418-.51-.953-.63-1.545l-.005-.024a5.352 5.352 0 01.093-2.49c.262-.915.777-1.701 1.536-2.269.06-.045.123-.09.186-.132-.159-1.493-.119-2.73.112-3.67.127-.518.314-.95.562-1.287.27-.368.614-.622 1.015-.737.266-.076.54-.059.797.042zm4.116 9.09c.936 0 1.8.313 2.446.855.63.527 1.005 1.235 1.005 1.94 0 .888-.406 1.58-1.133 2.022-.62.375-1.451.557-2.403.557-1.009 0-1.871-.259-2.493-.734-.617-.47-.963-1.13-.963-1.845 0-.707.398-1.417 1.056-1.946.668-.537 1.55-.849 2.485-.849zm0 .896a3.07 3.07 0 00-1.916.65c-.461.37-.722.835-.722 1.25 0 .428.21.829.61 1.134.455.347 1.124.548 1.943.548.799 0 1.473-.147 1.932-.426.463-.28.7-.686.7-1.257 0-.423-.246-.89-.683-1.256-.484-.405-1.14-.643-1.864-.643zm.662 1.21l.004.004c.12.151.095.37-.056.49l-.292.23v.446a.375.375 0 01-.376.373.375.375 0 01-.376-.373v-.46l-.271-.218a.347.347 0 01-.052-.49.353.353 0 01.494-.051l.215.172.22-.174a.353.353 0 01.49.051zm-5.04-1.919c.478 0 .867.39.867.871a.87.87 0 01-.868.871.87.87 0 01-.867-.87.87.87 0 01.867-.872zm8.706 0c.48 0 .868.39.868.871a.87.87 0 01-.868.871.87.87 0 01-.867-.87.87.87 0 01.867-.872zM7.44 2.3l-.003.002a.659.659 0 00-.285.238l-.005.006c-.138.189-.258.467-.348.832-.17.692-.216 1.631-.124 2.782.43-.128.899-.208 1.404-.237l.01-.001.019-.034c.046-.082.095-.161.148-.239.123-.771.022-1.692-.253-2.444-.134-.364-.297-.65-.453-.813a.628.628 0 00-.107-.09L7.44 2.3zm9.174.04l-.002.001a.628.628 0 00-.107.09c-.156.163-.32.45-.453.814-.29.794-.387 1.776-.23 2.572l.058.097.008.014h.03a5.184 5.184 0 011.466.212c.086-1.124.038-2.043-.128-2.722-.09-.365-.21-.643-.349-.832l-.004-.006a.659.659 0 00-.285-.239h-.004z'
  ] },
  openrouter: { title: 'OpenRouter', d: [
    'M18.654 3.87a5.087 5.087 0 110 10.174L23.7 19.09c.64.641.187 1.737-.72 1.737H8.48a8.479 8.479 0 010-16.958h10.175zM8.479 7.26a5.087 5.087 0 100 10.176 5.087 5.087 0 000-10.175z'
  ] }
}

// Which mark a model gets: from its own name first, then from its provider. A route's other words (an assignee, a
// lane) are never read: a profile named after one company can run another's model. The rules
// are the omher app's. Empty: no known mark, and nothing is drawn.
const MODEL_MARK_RULES = [
  [/claude|opus|sonnet|haiku|fable|anthropic/i, 'claude'],
  [/\bgpt|(^|[/\s-])o[1-9]\b|openai|codex|chatgpt/i, 'openai'],
  [/gemini|gemma|google/i, 'gemini'],
  [/deepseek/i, 'deepseek'],
  [/grok|x-ai|\bxai\b/i, 'grok'],
  [/kimi|moonshot/i, 'kimi'],
  [/glm|zhipu|z-ai|\bzai\b/i, 'zhipu'],
  [/qwen|qwq|alibaba/i, 'qwen'],
  [/mistral|mixtral|codestral|magistral|devstral/i, 'mistral'],
  [/llama|\bmeta\b/i, 'meta']
]
const PROVIDER_MARK_RULES = [
  [/openrouter/i, 'openrouter'],
  [/ollama/i, 'ollama'],
  [/claude|anthropic/i, 'claude'],
  [/openai|codex/i, 'openai'],
  [/gemini|google/i, 'gemini'],
  [/deepseek/i, 'deepseek'],
  [/xai|x-ai|grok/i, 'grok']
]
export function modelMarkId(model, provider) {
  const named = function (rules, text) {
    const found = rules.find(function (rule) {
      return rule[0].test(text)
    })
    return found ? found[1] : ''
  }
  return named(MODEL_MARK_RULES, safeText(model)) || named(PROVIDER_MARK_RULES, safeText(provider))
}

// Whether the app draws its redesigned shell: the mark on the root that the stylesheet's gate reads.
export function redesignedShell() {
  const root = typeof document !== 'undefined' && document ? document.documentElement : null
  return !!root && typeof root.getAttribute === 'function' && root.getAttribute('data-shell') === 'portal'
}

// The order the pane draws its sections in. The classic shell keeps the OMH TUI's order. The redesigned shell's pane
// sits beside a chat as one of its side panels, read at a glance by someone running agents: the run and what failed
// in it come first, then who is working and the head's own plan, what OMH caught after them, and what it cost last.
// What joins the parts of one line: the OMH TUI's middle dot in the classic shell, a comma in the redesigned one,
// where a line is read as a sentence.
export function joinParts(parts, redesigned) {
  return parts.filter(Boolean).join(redesigned ? ', ' : ' · ')
}

export function sectionOrder(redesigned) {
  return redesigned ? ['dag', 'agents', 'plan', 'catches', 'usage'] : ['usage', 'catches', 'plan', 'dag', 'agents']
}

// Whether a section the person never folded or opened starts open: every one, but the redesigned shell's usage, which
// starts as its one line (tokens and cost in its header).
export function startsOpen(id, redesigned) {
  return !(redesigned && id === 'usage')
}

export function pollInterval(busy) {
  return busy ? BUSY_POLL_MS : POLL_MS
}

// The page's reads hold only dag runs, and `omh_dag` says when it wrote one. Once one such event has reached this
// window the event is what moves the page, and its timer is the floor under a run written from a process with no
// Desktop window (a chat on another channel) or a child that ended before the head settled it.
export function pagePollInterval(busy) {
  return pushSeen ? PUSHED_POLL_MS : pollInterval(busy)
}

export function scopeLabel(sessionId) {
  return sessionId ? t('scopeSession') : t('scopeAll')
}

// ---------------------------------------------------------------------------
// Formatters ported from the retired Hermes status widget, as the OMH TUI
// panels' are, so the surfaces spell one figure the same way: 77.0k, 4m 2s,
// ~$0.0431, category:architect(model:effort).
// ---------------------------------------------------------------------------

// Parentheses stay in the allowlist because the row identity is SHAPED by
// them: `category:architect(claude...)` and `turn 3 (12 tools)`.
// Same rule as the OMH TUI panels: whole escape sequences out,
// then letters, digits and ordinary punctuation in (`person's` must not become `persons`).
const ESCAPE_SEQUENCE = /\x1b\[[0-?]*[ -\/]*[@-~]?|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[ -\/]*[0-~]?/g
export function sanitizeText(value) {
  return String(value ?? '')
    .replace(ESCAPE_SEQUENCE, '')
    .replace(/[^\p{L}\p{N} .:/_·|+()\[\]!\-',;?"#%&=@~]/gu, '')
}
export function safeText(value) {
  return sanitizeText(value).slice(0, 96)
}
// The reader caps an action title at 140 characters; the row's tooltip is
// the one place that shows it whole, so it takes a longer cut than safeText.
export function longText(value) {
  return sanitizeText(value).slice(0, 160)
}

// One decimal always kept above a thousand, bare integers under it; a
// recorded zero renders as `0`, not as nothing.
export function tokenCountText(value) {
  if (!Number.isFinite(value) || exceeds(0, value)) return ''
  if (exceeds(1000, value)) return `${Math.floor(value)}`
  const thousands = exceeds(999_950, value)
  const amount = thousands ? value / 1000 : value / 1_000_000
  return `${amount.toFixed(1)}${thousands ? 'k' : 'm'}`
}

// A moment on the local wall clock, `HH:MM:SS`; with `withDay`, `M/D HH:MM:SS` for a window that crosses midnight.
function clockText(seconds, withDay) {
  if (!Number.isFinite(seconds)) return ''
  const at = new Date(seconds * 1000)
  const pad = function (value) {
    return String(value).padStart(2, '0')
  }
  const time = `${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}`
  return withDay ? `${at.getMonth() + 1}/${at.getDate()} ${time}` : time
}

export function elapsedText(value) {
  if (!Number.isFinite(value)) return ''
  const seconds = Math.max(0, Math.floor(value))
  if (exceeds(60, seconds)) return `${seconds}s`
  if (exceeds(3600, seconds)) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
  return `${Math.floor(seconds / 3600)}h ${String(Math.floor(seconds / 60) % 60).padStart(2, '0')}m`
}

// An approximation keeps its `~`, a confirmed zero shows its provenance
// marker, an unvouched zero shows nothing.
export function costSegmentText(row) {
  if (!Number.isFinite(row.cost_usd)) return ''
  if (exceeds(row.cost_usd, 0)) return `${row.cost_approximate ? '~' : ''}$${row.cost_usd.toFixed(4)}`
  if (row.cost_approximate) return ''
  const provenance = safeText(row.cost_status) || safeText(row.cost_source)
  return provenance ? `$${row.cost_usd.toFixed(4)} (${enumWord('cost', provenance)})` : ''
}

// Reader enum ids are never shown as written: the few with a plainer word
// get it, the rest lose their underscores.
const HUMAN_STATES = { blocked_by_dependency: 'waiting', already_completed: 'done', dry_run_planned: 'planned' }

export function humanState(raw) {
  const word = safeText(raw)
  return own(HUMAN_STATES, word) ? HUMAN_STATES[word] : word.replace(/_/g, ' ')
}

// The word a state is shown as, in the app's language. `humanState` keeps
// the canonical English word that colours and logic key on; this is only
// what the eye reads. A word no table knows is shown as `humanState` has it.
export function stateWord(raw, locale) {
  const word = humanState(raw)
  if (!word) return ''
  return enumWord('word', word, locale)
}

// A reader enum id through one family of table keys (`word`, `cost`):
// `executor_not_ready` asks `wordExecutorNotReady`. An id no table knows is
// shown as `humanState` has it.
function enumKey(prefix, raw) {
  return `${prefix}${safeText(raw)
    .split(/[_ ]+/)
    .filter(Boolean)
    .map(function (part) {
      return part.charAt(0).toUpperCase() + part.slice(1)
    })
    .join('')}`
}

function enumWord(prefix, raw, locale) {
  const key = enumKey(prefix, raw)
  const answer = t(key, {}, locale)
  return answer === key ? humanState(raw) : answer
}

// A stuck unit's reason (`omh.coding.unit_progress`): a fixed label, or a
// fixed prefix with the offending line after the colon, which stays as data.
const REASON_PREFIXES = {
  repeated_error: 'reasonRepeatedError',
  account_limit: 'reasonAccountLimit',
  permission_blocked: 'reasonPermissionBlocked',
  data_missing: 'reasonDataMissing'
}

export function reasonWord(raw, locale) {
  const reason = safeText(raw)
  if (!reason) return ''
  const colon = reason.indexOf(':')
  if (colon !== -1 && own(REASON_PREFIXES, reason.slice(0, colon))) {
    return t(REASON_PREFIXES[reason.slice(0, colon)], { detail: reason.slice(colon + 1).trim() }, locale)
  }
  return enumWord('reason', reason, locale)
}

function gatewayWord(state) {
  const key = `gateway${String(state).charAt(0).toUpperCase()}${String(state).slice(1)}`
  const answer = t(key)
  return answer === key ? String(state) : answer
}

// The colour a state word is drawn in: the accent for running, yellow for
// waiting or blocked, red for failed, grey for done; anything else (a board
// status such as `review` or `todo`) is neutral.
const WORD_TONES = {
  running: 'accent',
  stuck: 'warn',
  blocked: 'warn',
  stale: 'warn',
  waiting: 'warn',
  interrupted: 'warn',
  failed: 'error',
  done: 'muted',
  completed: 'muted',
  archived: 'muted',
  skipped: 'muted',
  planned: 'muted'
}

export function wordTone(word) {
  return own(WORD_TONES, word) ? WORD_TONES[word] : 'tertiary'
}

// What is live, most pressing first: running, failed, blocked, each with its
// own colour and at most two of them, the same segments the status bar
// opens with. A failed lane is its own word, not folded into blocked.
export function countSegments(agents) {
  const running = Number(agents.running) || 0
  const failed = Number(agents.failed) || 0
  const blocked = Number(agents.blocked) || 0
  return [
    running ? { text: t('stateRunning', { count: running }), tone: 'accent' } : null,
    failed ? { text: t('stateFailed', { count: failed }), tone: 'error' } : null,
    blocked ? { text: t('stateBlocked', { count: blocked }), tone: 'warn' } : null
  ]
    .filter(Boolean)
    .slice(0, 2)
}

// The header's phrase from the agent counts: the live counts, else done,
// else `active` for a live run with nothing counted yet.
export function hudStateLabel(active, agents) {
  if (!active) return t('stateIdle')
  const live = countSegments(agents)
  if (live.length) return live.map(function (segment) {
    return segment.text
  }).join(' · ')
  const done = Number(agents.completed) || 0
  if (done) return t('stateDone', { count: done })
  return t('stateActive')
}

const MAESTRO_EXECUTOR_SHORT_NAMES = { codex: 'codex', claude_code: 'claude', pi_family_runtime: 'pi', hermes_local: 'hermes' }

// The route column shows WHICH model runs, not who serves it: the label
// keeps only the segment after the last slash. Shapes, as the TUI draws
// them: `category:architect(model:effort)`, `category:quick(model fallback)`,
// `category:deep(model inherit)`, `inherit(model:effort)`, a bare
// `model:effort`, `(codex/maestro model)` and `kanban/assignee(model:effort)`.
export function routeIdentity(row) {
  const modelName = safeText(row.model).split('/').pop()
  const model = [modelName, safeText(row.effort)].filter(Boolean).join(':')
  const dispatchLane = safeText(row.dispatch_lane)
  const dispatchExecutor = safeText(row.executor_profile)
  const executorName = own(MAESTRO_EXECUTOR_SHORT_NAMES, dispatchExecutor) ? MAESTRO_EXECUTOR_SHORT_NAMES[dispatchExecutor] : dispatchExecutor
  const dispatchIdentity = dispatchLane ? `(${executorName}/${dispatchLane}${modelName ? ` ${modelName}` : ''})` : ''
  const category = safeText(row.category)
  const routeOrigin = safeText(row.route_origin)
  const routeCategory = safeText(row.route_category)
  const routeTag = routeOrigin === 'fallback' ? 'fallback' : routeOrigin === 'exhausted_to_inherit' ? 'inherit' : ''
  const routeDetail = [model, routeTag].filter(Boolean).join(' ')
  const displayCategory = routeOrigin === 'exhausted_to_inherit' && routeCategory ? routeCategory : category
  const route =
    displayCategory === 'inherit'
      ? `inherit${model ? `(${model})` : ''}`
      : displayCategory
        ? `category:${displayCategory}${routeDetail ? `(${routeDetail})` : ''}`
        : model
  const routeKind = routeOrigin === 'fallback' || routeOrigin === 'exhausted_to_inherit' ? 'route-fallback' : 'route'
  if (safeText(row.lane_backend) === 'kanban') {
    const assignee = safeText(row.assignee) || t('routeUnassigned')
    const effort = safeText(row.effort)
    const detail = modelName ? `${modelName}${effort ? `:${effort}` : ''}` : ''
    return { kind: 'kanban', text: `kanban/${assignee}${detail ? `(${detail})` : ''}` }
  }
  return dispatchLane ? { kind: 'maestro', text: dispatchIdentity } : { kind: routeKind, text: route }
}

// The identity's seams, as the TUI's grammar has them: after the `category:`
// literal and before the model parenthesis. The route cell now truncates
// with an ellipsis instead of wrapping, so the pane no longer splits on
// these; tests still read the grammar through them.
export function routeFragments(text) {
  const pieces = []
  let remainder = text
  if (remainder.startsWith('category:')) {
    pieces.push('category:')
    remainder = remainder.slice('category:'.length)
  }
  const paren = remainder.indexOf('(')
  if (exceeds(paren, 0)) {
    pieces.push(remainder.slice(0, paren))
    remainder = remainder.slice(paren)
  }
  if (remainder) pieces.push(remainder)
  return pieces
}

// The tag names what runs the row: `bot` is a board worker, `sub` a
// delegate_task child of this session, `main` the Maestro binding row; a
// dispatched executor row carries no tag, as in the TUI. A `sub` row is a
// subagent AGENTS lists unless the drawn graph holds it.
export function kindTag(row, main) {
  if (main) return 'main'
  if (safeText(row.lane_backend) === 'kanban') return 'bot'
  return safeText(row.dispatch_lane) || safeText(row.executor_profile) ? '' : 'sub'
}

function isRunningRow(row) {
  return !row.state || row.state === 'running'
}

// A row that is neither a Maestro dispatch nor a board lane: a subagent,
// listed first in AGENTS. ROUTES keeps the rows OMH dispatched, the Maestro
// and Kanban lanes.
function isSubagentRow(row) {
  return kindTag(row, false) === 'sub'
}

// Every count the pane shows is taken from the same rows: the header, the
// status item, the subagent line and the ROUTES rows cannot disagree,
// because they partition one list. Rows count only while the reader calls
// the session active, as the TUI's agent block does. A row the reader capped
// (`+N more`) is not counted; the reader orders running rows first before
// it caps, so the cap drops settled rows before running ones.
// The short child session ids (`session_tail`) of the native lanes an active
// delegation graph draws, as the TUI's `_graph_sessions` reads them. An
// `outside_dag` lane is a child the drawn run did not bind: it stays a row of
// AGENTS, so AGENTS never says it has none while one is running; `outside`
// counts it in anyway, for the question whether the graph draws any child.
function graphSessions(payload, outside) {
  const graph = payload && payload.delegation_graph
  if (!graph || graph.status !== 'active' || graph.source !== 'native') return new Set()
  return new Set(
    rows(graph.nodes)
      .filter(function (node) {
        return outside === true || node.outside_dag !== true
      })
      .map(function (node) {
        return safeText(node.session_tail)
      })
      .filter(Boolean)
  )
}

const UNSTARTED_LANE_STATES = new Set(['waiting', 'prepared', 'ready'])

// Count subagent lanes an active native DAG already draws (including hidden/counts-only
// lanes), while excluding unstarted waiting/prepared plan nodes that never launched a child.
function graphSubagentCount(graph, listedNative) {
  if (!graph || graph.status !== 'active' || graph.source !== 'native') return 0
  let count = countOf(lanesOf(graph), function (node) {
    if (node.outside_dag === true && listedNative && listedNative.has(safeText(node.session_tail))) return false
    return !!safeText(node.session_tail) || !UNSTARTED_LANE_STATES.has(safeText(node.state))
  })
  const hiddenByState = graph.hidden_by_state && typeof graph.hidden_by_state === 'object' ? graph.hidden_by_state : null
  if (hiddenByState) {
    Object.keys(hiddenByState).forEach(function (state) {
      if (!UNSTARTED_LANE_STATES.has(state)) count += Math.max(0, Number(hiddenByState[state]) || 0)
    })
  } else if (exceeds(Number(graph.hidden_nodes) || 0, 0) && !safeText(graph.dag_run)) {
    count += Math.max(0, Number(graph.hidden_nodes) || 0)
  }
  return count
}

export function agentTally(payload) {
  const active = !!(payload && payload.active)
  const main = active ? rows(payload.maestro && payload.maestro.rows).slice(0, 1) : []
  const graph = payload && payload.delegation_graph
  const drawn = active ? graphSessions(payload) : new Set()
  const drawsChildren = active && graphSessions(payload, true).size
  const nativeRows = active ? rows(payload.subagents && payload.subagents.rows) : []
  // A native row whose child the delegation graph draws is left out, so one
  // lane is not counted twice (the TUI's `_agents_view` does the same).
  const listed = nativeRows.filter(function (row) {
    return !drawn.size || safeText(row.role) !== 'hermes-native' || !drawn.has(safeText(row.task_id))
  })
  const hiddenRows = active ? Number(payload.subagents && payload.subagents.hidden_rows) || 0 : 0
  const hiddenInGraph = drawsChildren
    ? Math.min(hiddenRows, Math.max(0, Number(payload.subagents && payload.subagents.hidden_in_graph) || 0))
    : 0
  const subagents = listed.filter(isSubagentRow)
  const routes = main.concat(
    listed.filter(function (row) {
      return !isSubagentRow(row)
    })
  )
  const all = main.concat(listed)
  const listedNative = new Set(
    listed
      .filter(function (row) {
        return safeText(row.role) === 'hermes-native'
      })
      .map(function (row) {
        return safeText(row.task_id)
      })
      .filter(Boolean)
  )
  // The lanes an active native graph draws stand in for the rows left out
  // above, so the header and status bar still count them, each once.
  // An outside lane is counted by its row when AGENTS lists it, and by its
  // graph lane when the activity-row cap dropped that row.
  const lanes = drawsChildren
    ? lanesOf(payload.delegation_graph).filter(function (node) {
        return node.outside_dag !== true || !listedNative.has(safeText(node.session_tail))
      })
    : []
  const inGraph = Math.max(nativeRows.length - listed.length + hiddenInGraph, graphSubagentCount(graph, listedNative))
  const laneCount = function (states) {
    return countOf(lanes, function (node) {
      return states.includes(node.state)
    })
  }
  return {
    routes,
    subagents,
    running: countOf(all, isRunningRow) + laneCount(['running', 'dispatched']),
    blocked:
      countOf(all, function (row) {
        return row.state === 'blocked'
      }) + laneCount(['stuck', 'interrupted']),
    failed:
      countOf(all, function (row) {
        return row.state === 'failed'
      }) + laneCount(['failed']),
    done:
      countOf(all, function (row) {
        return row.state === 'done'
      }) + laneCount(['done']),
    subagentsRunning: countOf(subagents, isRunningRow),
    hidden: hiddenRows - hiddenInGraph,
    inGraph
  }
}

function tallyCounts(tally) {
  return { running: tally.running, failed: tally.failed, blocked: tally.blocked, completed: tally.done }
}

export function stateSummary(payload) {
  return hudStateLabel(!!(payload && payload.active), tallyCounts(agentTally(payload)))
}

// Running, or live with nothing counted yet (`active`), is the accent;
// failed is red; blocked is yellow; idle and finished stay grey.
export function stateTone(payload) {
  const tally = agentTally(payload)
  if (tally.running) return 'accent'
  if (tally.failed) return 'error'
  if (tally.blocked) return 'warn'
  return payload && payload.active && !tally.done ? 'accent' : 'tertiary'
}

// The header's segments, each in its own colour: the live counts while any
// runs, failed or is blocked, else the one phrase in the state's tone.
export function headerSegments(payload) {
  const active = !!(payload && payload.active)
  const live = active ? countSegments(tallyCounts(agentTally(payload))) : []
  return live.length ? live : [{ text: stateSummary(payload), tone: stateTone(payload) }]
}

export function headerLabel(payload) {
  return stateSummary(payload)
}

// The native subagents counted in one line, AGENTS' title. The reader's `+N more` (rows it capped,
// of any kind) closes ROUTES when there are routes, else this line.
export function subagentSummary(payload) {
  const tally = agentTally(payload)
  const parts = []
  if (tally.subagents.length) parts.push(t('subagentsSummary', { count: tally.subagents.length }))
  const quiet = redesignedShell()
  if (exceeds(tally.subagentsRunning, 0)) parts.push(quiet ? t('stateRunning', { count: tally.subagentsRunning }) : `● ${tally.subagentsRunning}`)
  if (tally.hidden && !tally.routes.length) parts.push(t('subagentsMore', { count: tally.hidden }))
  return joinParts(parts, quiet)
}

// The badge row: the session-wide findings the TUI header draws, each only
// when the reader observed it. A badge is muted unless it is a waiting or
// blocked finding (warn) or a danger (yolo on, a repeat escalated to a
// person: destructive). yolo off is the default and is not drawn.
export function chipList(payload) {
  const chips = []
  const repeat = payload.repeat || {}
  const repeatCount = Number(repeat.consecutive) || 0
  const repeatPeriod = Number(repeat.period) || 1
  const repeatStage = reaches(Number(repeat.intercepted) || 0, 1) ? safeText(repeat.stage) : ''
  if (repeat.status === 'observed' && reaches(repeatCount, 2)) {
    const words = [t('chipRepeat', { count: repeatCount })]
    if (exceeds(repeatPeriod, 1)) words.push(t('chipRepeatCycle', { period: repeatPeriod }))
    if (repeatStage === 'blocking') words.push(t('chipRepeatBlocked'))
    else if (repeatStage === 'approval') words.push(t('chipRepeatApproval'))
    chips.push({
      key: 'repeat',
      text: words.join(' '),
      variant: repeatStage === 'approval' ? 'destructive' : repeatStage === 'blocking' ? 'warn' : 'muted'
    })
  }
  const board = payload.kanban || {}
  if (exceeds(Number(board.rows_total) || 0, 0)) {
    const parts = [
      ['○', board.queued],
      ['●', board.running],
      ['▲', board.blocked]
    ]
      .filter(function (part) {
        return exceeds(Number(part[1]) || 0, 0)
      })
      .map(function (part) {
        return `${part[0]}${Number(part[1])}`
      })
    chips.push({ key: 'board', text: parts.length ? t('chipBoard', { detail: parts.join(' ') }) : t('chipBoardIdle'), variant: 'muted' })
  }
  if (board.dispatcher_presence === 'not_observed') {
    chips.push({ key: 'dispatcher', text: t('chipDispatcher'), variant: 'warn' })
  }
  const activity = payload.activity || {}
  if (activity.live && activity.post_tool_call_observed) {
    chips.push({
      key: 'tools',
      text: t('chipTools', { count: Number(activity.open_call_count) || 0, elapsed: elapsedText(activity.oldest_open_elapsed_seconds) || '0s' }),
      variant: 'muted'
    })
  }
  const yolo = payload.yolo || {}
  if (yolo.status === 'observed' && yolo.enabled) {
    chips.push({ key: 'yolo', text: t('chipYolo'), variant: 'destructive' })
  }
  const shot = payload.parallel_shot || {}
  // No chip shows a number below 2: calls that never overlapped were no parallel shot (the TUI's `_shot_badge`).
  if (shot.status === 'observed') {
    const open = Number(shot.open_count) || 0
    const peak = Number(shot.peak_open_count) || 0
    if (exceeds(open, 1)) chips.push({ key: 'shot', text: t('chipShot', { count: open }), variant: 'muted' })
    else if (exceeds(peak, 1)) {
      const observedAt = shot.observed_at ? Date.parse(shot.observed_at) : NaN
      const age = Number.isFinite(observedAt) ? elapsedText(Math.max(0, (Date.now() - observedAt) / 1000)) : ''
      chips.push({ key: 'shot', text: age ? t('chipShotAgo', { count: peak, age }) : t('chipShot', { count: peak }), variant: 'muted' })
    }
  }
  return chips
}

// ---------------------------------------------------------------------------
// Catches: the moments OMH caught a model mistake in the reading session,
// oldest first, worded as the TUI's `_catch_sentence` words them. An entry
// that cannot be worded (an unknown kind, a missing number) is left out.
// ---------------------------------------------------------------------------

export const CATCH_EMOJI = { repeat_loop: '🔁', truncated_read: '📖', plan_continued: '📋', unarmed_wait: '⏰' }
// A catch that stopped or flagged something reads as a warning; one that steered the work on, as the accent.
const CATCH_TONE = { repeat_loop: 'warn', unarmed_wait: 'warn' }

function catchNumber(entry, name) {
  return Number.isInteger(entry[name]) ? entry[name] : 0
}

export function catchSentence(entry) {
  const kind = entry.kind
  const laps = catchNumber(entry, 'laps')
  const period = catchNumber(entry, 'period')
  if (kind === 'repeat_loop' && exceeds(laps, 0) && exceeds(period, 0)) {
    return period === 1 ? t('catchLoop', { laps }) : t('catchCycle', { period, laps })
  }
  if (kind === 'truncated_read' && exceeds(catchNumber(entry, 'offset'), 0)) {
    return t('catchReread', { offset: catchNumber(entry, 'offset') })
  }
  if (kind === 'plan_continued' && exceeds(catchNumber(entry, 'open_items'), 0)) {
    return t('catchPlan', { count: catchNumber(entry, 'open_items') })
  }
  if (kind === 'unarmed_wait') return t('catchWait')
  return ''
}

export function catchRows(payload) {
  const found = []
  for (const entry of rows(payload && payload.catches)) {
    const seq = entry.seq
    if (!Number.isInteger(seq) || exceeds(0, seq)) continue
    const kind = String(entry.kind)
    const emoji = own(CATCH_EMOJI, kind) ? CATCH_EMOJI[kind] : ''
    const text = emoji ? catchSentence(entry) : ''
    if (text) found.push({ seq, emoji, text, tone: own(CATCH_TONE, kind) ? CATCH_TONE[kind] : 'accent' })
  }
  return found
}

// ---------------------------------------------------------------------------
// Plan
// ---------------------------------------------------------------------------

// The TUI's plan window: `limit` items anchored one before the first
// unfinished item, so current work is always on screen.
export function planWindow(items, limit = PLAN_WINDOW_ROWS) {
  const total = items.length
  const firstRemaining = items.findIndex(function (item) {
    return item.state !== 'done'
  })
  const anchor = exceeds(0, firstRemaining) ? 0 : Math.max(0, firstRemaining - 1)
  const start = exceeds(total, limit) ? Math.min(anchor, total - limit) : 0
  const end = Math.min(total, start + limit)
  return { start, end, earlier: start, later: total - end }
}

// The items above the window fold to `✓ N done` when every one of them is
// done (the TUI's `_done_fold`), else to `… N earlier tasks`.
export function foldLabels(items, window) {
  const before = items.slice(0, window.start)
  const allDone = before.every(function (item) {
    return item.state === 'done'
  })
  return {
    earlier: window.earlier ? (allDone ? t('planFoldDone', { count: window.earlier }) : t('planFoldEarlier', { count: window.earlier })) : '',
    later: window.later ? t('planFoldLater', { count: window.later }) : ''
  }
}

function depthOf(item) {
  const depth = Number(item.depth)
  return Number.isInteger(depth) && exceeds(depth, 0) ? Math.min(depth, 3) : 0
}

// Consecutive items of one phase form a group; the phase is drawn once, on
// the group's first item. A subtask with no phase continues its parent's.
export function planGroups(items) {
  const groups = []
  for (const item of items) {
    const phase = safeText(item.phase)
    const last = groups[groups.length - 1]
    if (last && (last.phase === phase || (!phase && exceeds(depthOf(item), 0)))) last.items.push(item)
    else groups.push({ phase, items: [item] })
  }
  return groups
}

const REASON_CHARS = 48 // TODO_BLOCKED_REASON_DISPLAY_CHARS, runtime_reader.py
function reasonOf(item) {
  const reason = safeText(item.blocked_reason)
  return exceeds(reason.length, REASON_CHARS) ? `${reason.slice(0, REASON_CHARS - 1)}…` : reason
}

// The reader marks a skipped step as a closed item carrying a reason
// (`counts.skipped` counts exactly those): it was closed, not worked.
export function itemState(item) {
  if (item.state === 'done') return reasonOf(item) ? 'skipped' : 'done'
  return item.state === 'active' ? 'active' : 'pending'
}

const ITEM_GLYPHS = { done: '✓', skipped: '–', active: '●', pending: '○' }

export function itemGlyph(item) {
  return ITEM_GLYPHS[itemState(item)]
}

// The bar fills by the steps WORKED: `done` less the skipped ones, which
// are a subset of `done`, so a plan that skipped half its steps never reads
// as a full bar.
export function planProgress(todo) {
  const counts = (todo && todo.counts) || {}
  const total = Math.max(0, Number(counts.total) || 0)
  const worked = Math.max(0, (Number(counts.done) || 0) - (Number(counts.skipped) || 0))
  const percent = exceeds(total, 0) ? Math.min(100, Math.round((worked / total) * 100)) : 0
  return { worked, total, percent, allDone: !!todo && todo.status === 'all_done' }
}

// The header count, worded as the TUI's `_plan_header`: `done/total` while
// open, `✓ worked/total` once finished, each with its skipped clause.
export function planCountText(todo) {
  const counts = todo.counts || {}
  const progress = planProgress(todo)
  const skipped = Number(counts.skipped) || 0
  const clause = exceeds(skipped, 0) ? ` ${t('planSkipped', { count: skipped })}` : ''
  if (progress.allDone) return `✓ ${progress.worked}/${progress.total}${clause}`
  return `${Number(counts.done) || 0}/${progress.total}${clause}`
}

// A plan whose steps Hermes' own `todo_list` holds (`native_todo`, the
// reader's `source`; `NATIVE_TODO_SOURCE` in native_todo.py). Hermes Desktop
// already draws that list in the composer's status stack -- a live Todos
// group while the turn runs, and on origin/main a "previous todos" disclosure
// after it (apps/desktop/src/app/chat/composer/status-stack/index.tsx, at
// v2026.9.7 and origin/main). Drawing the same items in this pane was the
// second checklist, so the section keeps only what Hermes cannot show: the
// open items carrying a reason omh_todo recorded, and the reader's stall
// finding. With neither, there is no PLAN section at all, and the status
// item never counts that plan either.
export const NATIVE_TODO_SOURCE = 'todo_list'

function omhHeldPlan(todo) {
  return todo.status === 'established' && todo.source !== NATIVE_TODO_SOURCE
}

// ---------------------------------------------------------------------------
// Delegation graph: the conversation's delegated lanes, while the reader
// calls the graph active. Once every lane has settled the TUI draws the run
// as one line (`dag_run_summary`), and so does the pane.
// ---------------------------------------------------------------------------

const SETTLED_LANE_STATES = new Set(['done', 'failed', 'interrupted', 'unknown'])
const LANE_STATE_ORDER = ['running', 'stuck', 'failed', 'dispatched', 'waiting', 'interrupted', 'unknown', 'done']
const LANE_GLYPHS = { running: '●', stuck: '!', failed: '▲', dispatched: '○', waiting: '○', interrupted: '▲', unknown: '?', done: '✓' }

function lanesOf(graph) {
  return rows(graph.nodes).filter(function (node) {
    return node.kind !== 'root'
  })
}

// The run's own lanes: an `outside_dag` lane is drawn beside the run, never counted as one of its nodes (the TUI
// header's `2 nodes · 2 done` leaves it out the same way).
function runLanesOf(graph) {
  return lanesOf(graph).filter(function (node) {
    return node.outside_dag !== true
  })
}

export function dagRunSummary(graph) {
  const lanes = runLanesOf(graph)
  const unsettled = lanes.some(function (node) {
    return !SETTLED_LANE_STATES.has(node.state)
  })
  if (!lanes.length || exceeds(Number(graph.hidden_nodes) || 0, 0) || graph.dag_open || unsettled) return ''
  const said = [
    t('dagDone', {
      done: countOf(lanes, function (node) {
        return node.state === 'done'
      }),
      total: lanes.length
    })
  ]
  for (const state of ['failed', 'interrupted', 'unknown']) {
    const count = countOf(lanes, function (node) {
      return node.state === state
    })
    if (count) said.push(t('dagStateCount', { count, state: stateWord(state) }))
  }
  // A dag-ulw node accepted while its handoff could not be read where its child wrote it (`dag_run.settle`).
  const unchecked = countOf(lanes, function (node) {
    return node.handoff_checked === false
  })
  if (unchecked) said.push(t('dagUnchecked', { count: unchecked }))
  return [t('sectionDag'), safeText(graph.name) || t('dagDefaultName')].concat(said).join(' · ')
}

export function laneMark(state) {
  return { glyph: own(LANE_GLYPHS, state) ? LANE_GLYPHS[state] : '○', tone: state === 'done' ? 'ok' : wordTone(state) }
}

// The DAG section's one line: the run's name and its counts while it runs, the
// TUI's settled summary once every lane has settled. Null without an active graph.
export function delegationView(payload) {
  const graph = payload && payload.delegation_graph
  if (!graph || graph.status !== 'active') return null
  if (graph.counts_only) return countsOnlyView(graph)
  const lanes = runLanesOf(graph)
  if (!lanes.length) return null
  const quiet = redesignedShell()
  const settled = dagRunSummary(graph)
  // A held DAG step may be grouped under interrupted by the transport.
  // Match the step's explicit status in Portal while retaining the underlying
  // state for the lifecycle, Classic glyphs and non-DAG delegations.
  const precise = quiet && graph.dag_run
  const order = precise ? LANE_STATE_ORDER.concat(STEP_STATUSES) : LANE_STATE_ORDER
  const tally = order.filter(function (state) {
    return state !== 'done'
  })
    .map(function (state) {
      return [
        state,
        countOf(lanes, function (node) {
          const status = precise && STEP_STATUSES.includes(node.status) ? node.status : node.state
          return status === state
        })
      ]
    })
    .filter(function (entry) {
      return entry[1]
    })
    .map(function (entry) {
      return quiet ? t('dagStateCount', { count: entry[1], state: reviewState(entry[0]) }) : `${LANE_GLYPHS[entry[0]]} ${entry[1]}`
    })
  const unchecked = countOf(lanes, function (node) {
    return node.handoff_checked === false
  })
  const name = safeText(graph.name) || t('dagDefaultName')
  const rest = [quiet ? tally.join(', ') : tally.join('  '), unchecked ? t('dagUnchecked', { count: unchecked }) : '']
  return {
    // The section is already labelled DAG and counts done/total, so the line is the run's name and what is not done.
    // The redesigned shell says the counts in words: `name: 1 running, 2 failed`.
    summary: quiet ? [name, joinParts(rest, true)].filter(Boolean).join(': ') : joinParts([name].concat(rest), false),
    settled: !!settled,
    done: countOf(lanes, function (node) {
      return node.state === 'done'
    }),
    total: lanes.length
  }
}

// A run too deep for the reader to send even its layers (`counts_only`): its name and its lanes counted by state.
function countsOnlyView(graph) {
  const states = graph.hidden_by_state && typeof graph.hidden_by_state === 'object' ? graph.hidden_by_state : {}
  const count = function (state) {
    return Object.keys(states).reduce(function (sum, raw) {
      return (humanState(raw) || 'unknown') === state ? sum + (Number(states[raw]) || 0) : sum
    }, 0)
  }
  const tally = LANE_STATE_ORDER.filter(count).map(function (state) {
    return t('dagStateCount', { count: count(state), state: stateWord(state) })
  })
  const total = Number(graph.hidden_nodes) || 0
  return {
    summary: [safeText(graph.name) || t('dagDefaultName')].concat(tally).join(' · '),
    settled: false,
    done: count('done'),
    total,
    note: t('dagCountsOnly', { total, layers: Number(graph.layer_count) || 0 })
  }
}

// The session's dag runs to switch between, newest first, or null where there is nothing to choose (fewer than two).
// `picked` is the run the person switched to; one the backend no longer lists is the newest, which is what it draws.
// `newest` is the run the pane follows when nothing is picked.
export function dagRunChoices(payload, picked) {
  const runs = rows(payload && payload.dag_runs).filter(function (item) {
    return safeText(item.run)
  })
  if (!exceeds(runs.length, 1)) return null
  const newest = safeText(runs[0].run)
  const current = runs.some(function (item) {
    return safeText(item.run) === picked
  })
    ? picked
    : newest
  return {
    newest,
    current,
    options: runs.map(function (item, index) {
      const run = safeText(item.run)
      const label = t('dagPickOption', { name: safeText(item.name) || run, state: stateWord(item.state) || '?', count: Number(item.nodes) || 0 })
      return { run, label: index ? label : label + t('dagPickLatest') }
    })
  }
}

// ---------------------------------------------------------------------------
// State tones, in the TUI's meaning (`panels.dag_style`): a card's border,
// glyph, title and status words in its node's state colour, edges as quiet
// marks, an edge into a running node in the accent.
// ---------------------------------------------------------------------------

const DRAWING_STATE_TONES = {
  root: 'accent',
  selected: 'accent',
  running: 'accent',
  stuck: 'warn',
  failed: 'error',
  interrupted: 'error',
  // Done is green on the pane, where the TUI draws it in the accent: a settled run should read settled at a glance.
  done: 'ok',
  dispatched: 'warn',
  waiting: 'muted',
  unknown: 'muted'
}
const DRAWING_KIND_TONES = {
  header: 'secondary',
  title: 'primary',
  category: 'tertiary',
  model: 'tertiary',
  group: 'tertiary',
  parents: 'tertiary',
  dependency: 'tertiary',
  more: 'tertiary',
  unknown: 'muted',
  frontier: 'mark',
  edge: 'mark'
}
const DRAWING_STATE_KINDS = new Set(['node', 'node-title', 'node-word', 'glyph', 'status'])

// The tone a role is painted in (`node:running`, `status:failed`, `edge`), as
// the TUI's renderer names them; a role the pane does not know is plain.
export function segmentTone(role) {
  const text = String(role || '')
  const colon = text.indexOf(':')
  const kind = colon === -1 ? text : text.slice(0, colon)
  const state = colon === -1 ? '' : text.slice(colon + 1)
  if (DRAWING_STATE_KINDS.has(kind)) {
    const tone = own(DRAWING_STATE_TONES, state) ? DRAWING_STATE_TONES[state] : 'muted'
    // A border is a mark: a settled or waiting box is drawn in the mark's grey, never the word's.
    return kind === 'node' && (tone === 'tertiary' || tone === 'muted') ? 'mark' : tone
  }
  if (kind === 'connector') return state === 'running' ? 'accent' : 'mark'
  return own(DRAWING_KIND_TONES, kind) ? DRAWING_KIND_TONES[kind] : ''
}

// ---------------------------------------------------------------------------
// The DAG view. Every graph the pane draws -- a dag-ulw run (the one carrying
// `dag_topology`), a verified fanout, the native delegation tree, the runtime
// graph -- is drawn the same way: cards a pointer or a finger can open, a row
// per layer, an edge per dependency, a strip of figures, the open lane's
// detail and the run's stats. A big run folds by layer instead of changing
// its look. Every figure is one the reader sent: tokens and cost are added up
// here, and the critical path and the bottlenecks are the backend's (only a
// dag-ulw run has them).
// ---------------------------------------------------------------------------

function positive(value) {
  return Number.isFinite(value) && exceeds(value, 0) ? value : 0
}

// What one lane counted, from its `usage` (its auxiliary calls included), output from `output_tokens` where the
// usage names none. `reported` is whether the input and cache counts were read at all; a cost Hermes recorded,
// a reported zero too, is `cost`.
export function laneUsage(record) {
  const usage = record && record.usage && typeof record.usage === 'object' ? record.usage : null
  const output = positive(usage && Number.isFinite(usage.output) ? usage.output : record && record.output_tokens)
  const cost = usage && Number.isFinite(usage.cost_usd) && reaches(usage.cost_usd, 0) ? usage.cost_usd : null
  return {
    seen: !!usage || exceeds(output, 0),
    reported: !!usage,
    input: usage ? positive(usage.input) : 0,
    read: usage ? positive(usage.cache_read) : 0,
    write: usage ? positive(usage.cache_write) : 0,
    output,
    cost,
    estimated: !!(usage && usage.cost_estimated),
    partial: !!(usage && usage.cost_partial)
  }
}

// Lanes' usage added up. `lanes` counts those that counted anything, `priced` those Hermes priced.
export function sumUsage(list) {
  const total = { lanes: 0, priced: 0, input: 0, read: 0, write: 0, output: 0, cost: null, estimated: false, partial: false }
  list.forEach(function (usage) {
    if (!usage.seen) return
    total.lanes += 1
    total.input += usage.input
    total.read += usage.read
    total.write += usage.write
    total.output += usage.output
    if (usage.cost !== null) {
      total.cost = (total.cost || 0) + usage.cost
      total.priced += 1
      total.estimated = total.estimated || usage.estimated
      total.partial = total.partial || usage.partial
    }
  })
  return total
}

// The prompt side: what the model was sent, whether or not the cache answered it.
export function promptTokens(usage) {
  return usage.input + usage.read + usage.write
}

export function allTokens(usage) {
  return promptTokens(usage) + usage.output
}

// Cache read over the prompt, or null where nothing was sent: no hit rate is not a zero one.
export function cacheHit(usage) {
  const prompt = promptTokens(usage)
  return exceeds(prompt, 0) ? usage.read / prompt : null
}

export function tokensText(count) {
  return exceeds(count, 0) ? tokenCountText(count) : '—'
}

export function percentText(ratio) {
  return ratio === null ? '—' : `${(ratio * 100).toFixed(1)}%`
}

// A recorded cost, a recorded zero as one; a dash where none was recorded. `partial` is a floor (some counted part
// has no cost), shown `≥$x` alone: a floor is not exact either way, so it carries no `~` beside it.
export function costText(cost, estimated, partial) {
  if (cost === null || !Number.isFinite(cost)) return '—'
  if (partial) return `≥$${Math.max(0, cost).toFixed(4)}`
  return exceeds(cost, 0) ? costSegmentText({ cost_usd: cost, cost_approximate: estimated }) : `$${(0).toFixed(4)}`
}

// Lanes' cost added up, a floor while a lane that counted tokens has no cost or its own cost is one: the priced
// part, not the run's total. A dash where no lane was priced.
export function sumCostText(total) {
  return costText(total.cost, total.estimated, total.partial || exceeds(total.lanes, total.priced))
}

// ---------------------------------------------------------------------------
// The usage board: this chat's own figures, apart from the DAG's. The host's
// stream and its context breakdown fill it; Hermes' recorded row (the HUD's
// `session_usage`) adds the cost and the cache counts the stream lacks; the
// wait for a first token is timed here, from the gateway events this window
// sees. A figure nothing reported is a dash, never a zero.
// ---------------------------------------------------------------------------

export const TTFT_KEEP = 10
const FIRST_TOKEN_EVENTS = ['message.delta', 'reasoning.delta', 'thinking.delta']
// What ends a turn on Hermes' stream, an interrupted or failed one included (`message.complete` carries its status).
const TURN_END_EVENTS = ['message.complete', 'error']
const PART_TONES = 8

export function newTurnClock() {
  return { started: Object.create(null), turns: Object.create(null) }
}

// Folds one gateway event into the clock: one pending start per chat. A turn
// starts at `message.start`; a start re-sent with the same `turn_id` keeps the
// first time, and any other start, one without a `turn_id` included (an older
// Hermes, or the bare start before a follow-up turn), replaces it. Its wait
// ends at the first streamed text of that turn; a turn's end, or an error,
// drops a start no text followed, so a dead turn never times the next one.
// True where a wait just ended.
export function noteTurnEvent(clock, type, sessionId, text, now, turnId) {
  if (!sessionId) return false
  if (TURN_END_EVENTS.includes(type)) {
    delete clock.started[sessionId]
    return false
  }
  if (!Number.isFinite(now)) return false
  const turn = typeof turnId === 'string' ? turnId : ''
  const pending = clock.started[sessionId]
  if (type === 'message.start') {
    if (!(pending && turn && pending.turn === turn)) clock.started[sessionId] = { at: now, turn }
    return false
  }
  if (!FIRST_TOKEN_EVENTS.includes(type) || !pending || typeof text !== 'string' || !text) return false
  if (pending.turn && turn && pending.turn !== turn) return false
  delete clock.started[sessionId]
  clock.turns[sessionId] = (clock.turns[sessionId] || []).concat([Math.max(0, now - pending.at)]).slice(-TTFT_KEEP)
  return true
}

const turnClock = newTurnClock()
const turnListeners = new Set()

export function latencyText(ms) {
  if (!Number.isFinite(ms) || exceeds(0, ms)) return ''
  return exceeds(1000, ms) ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`
}

export function speedText(tps) {
  return exceeds(tps, 0) ? `${tps.toFixed(exceeds(10, tps) ? 1 : 0)} t/s` : '—'
}

// The gateway's `session.stats` counters in the board's split, or null where
// the agent has not called the model (a gateway restart leaves it at zero).
export function gatewayUsage(stats) {
  if (!stats || typeof stats !== 'object' || !exceeds(positive(stats.api_calls), 0)) return null
  return {
    input: positive(stats.input_tokens),
    read: positive(stats.cache_read_tokens),
    write: positive(stats.cache_write_tokens),
    output: positive(stats.output_tokens)
  }
}

// The stream's figures in the board's split: its prompt total split by its
// cache hit rate, the share it reports, where it reports one.
function streamUsage(live) {
  const prompt = positive(live.prompt) || positive(live.input)
  const output = positive(live.output)
  if (!exceeds(prompt + output, 0)) return null
  const hit = Number.isFinite(live.cache_hit_pct) ? Math.max(0, Math.min(100, live.cache_hit_pct)) / 100 : 0
  const read = Math.round(prompt * hit)
  return { input: prompt - read, read, write: 0, output }
}

// `live` is the host's streamed usage of the focused chat, `stats` the
// gateway's `session.stats` answer for it, `saved` the chat's recorded row as
// the reader sent it, `stored` the focused chat's stored id, `breakdown` the
// host's context breakdown and `turns` the first-token waits (ms) this window
// timed. The tokens come from the most complete count: the recorded row (it
// spans every segment of the chat), or the gateway's counters where they run
// ahead of it (they count the turn in flight), else the stream. The row counts
// only for the chat it was read for, and a failed read (`error`) is no row.
// The board is never null: with nothing known it says so (`empty`).
export function usageBoard(input) {
  const live = input.live && typeof input.live === 'object' ? input.live : {}
  const stats = input.stats && typeof input.stats === 'object' ? input.stats : {}
  const sent = input.saved && typeof input.saved === 'object' ? input.saved : null
  const saved = sent && !sent.error && !!input.stored && sent.session_id === input.stored ? sent : {}
  const crumbs = input.breakdown && typeof input.breakdown === 'object' ? input.breakdown : {}
  const turns = Array.isArray(input.turns) ? input.turns : []
  const subs = input.withSubs && input.subs && exceeds(input.subs.lanes, 0) ? input.subs : null
  const recorded = {
    input: positive(saved.input),
    read: positive(saved.cache_read),
    write: positive(saved.cache_write),
    output: positive(saved.output)
  }
  const fromGateway = gatewayUsage(input.stats)
  const fromStream = streamUsage(live)
  let source = ''
  let main = null
  if (exceeds(allTokens(recorded), 0)) {
    source = 'recorded'
    main = recorded
  }
  if (fromGateway && exceeds(allTokens(fromGateway), main ? allTokens(main) : 0)) {
    source = 'gateway'
    main = fromGateway
  }
  if (!main && fromStream) {
    source = 'stream'
    main = fromStream
  }
  // A live stream is still a counted main chat when its persisted row has not landed yet.
  const mainCounted = !!main
  const split = main ? { ...main } : { input: 0, read: 0, write: 0, output: 0 }
  // With the subagents: their lanes' figures join the chat's own.
  if (subs) {
    split.input += subs.input
    split.read += subs.read
    split.write += subs.write
    split.output += subs.output
  }
  const prompt = promptTokens(split)
  const output = split.output
  const counted = prompt + output
  const hit = exceeds(prompt, 0) ? split.read / prompt : null
  // The stream may carry a cost, but does not say whether Hermes priced it, so it keeps the approximate mark.
  const recordedCost = Number.isFinite(saved.cost_usd)
  const streamedCost = !recordedCost && exceeds(positive(live.cost_usd), 0)
  const cost = recordedCost ? saved.cost_usd : streamedCost ? live.cost_usd : null
  const costAll = subs && (cost !== null || subs.cost !== null) ? (cost || 0) + (subs.cost || 0) : cost
  const costGuess = streamedCost || saved.cost_estimated === true || !!(subs && subs.estimated)
  const costFloor =
    (recordedCost && saved.cost_partial === true) ||
    // The gateway counted past the row: the row's cost no longer covers every token shown.
    (recordedCost && source === 'gateway') ||
    !!(subs && (subs.partial || exceeds(subs.lanes, subs.priced) || (cost === null && mainCounted)))
  // Context: the gateway's last prompt, else the stream's, else the breakdown's.
  const gatewayUsed = positive(stats.last_prompt_tokens)
  const used = gatewayUsed || positive(live.context_used) || positive(crumbs.context_used)
  const max = positive(stats.context_length) || positive(live.context_max) || positive(crumbs.context_max)
  const guess = gatewayUsed
    ? !!stats.context_source && stats.context_source !== 'provider_usage'
    : positive(live.context_used)
      ? live.context_estimated === true
      : crumbs.context_estimated === true
  const percent = exceeds(max, 0) && exceeds(used, 0) ? Math.min(100, Math.round((used / max) * 100)) : null
  const tps = positive(stats.tokens_per_s) || positive(live.avg_tps)
  const latency = positive(stats.avg_latency_s) || positive(live.avg_latency_s)
  const last = turns.length ? turns[turns.length - 1] : null
  const mean = turns.length
    ? turns.reduce(function (total, ms) {
        return total + ms
      }, 0) / turns.length
    : 0
  const listed = (Array.isArray(crumbs.categories) ? crumbs.categories : []).filter(function (entry) {
    return entry && exceeds(positive(entry.tokens), 0)
  })
  const sum = listed.reduce(function (total, entry) {
    return total + entry.tokens
  }, 0)
  const parts = listed.map(function (entry, index) {
    return { id: String(entry.id || index), label: String(entry.label || entry.id || ''), tokens: entry.tokens, share: entry.tokens / (exceeds(max, sum) ? max : sum) }
  })
  const empty = !(exceeds(counted, 0) || exceeds(used, 0) || parts.length || turns.length || exceeds(tps, 0))
  const marked = guess ? '~' : ''
  const speed = speedText(tps)
  const ttft = last === null ? '—' : latencyText(last)
  return {
    empty,
    // Speed and first-token wait stay on the board itself (owner, 2026-11-22); their averages are the card's.
    pace: [{ label: t('ubSpeed'), value: speed }, { label: t('ubTtft'), value: ttft }],
    source,
    model: String(stats.model || live.model || saved.model || crumbs.model || ''),
    calls: Math.max(positive(stats.api_calls), positive(live.calls)),
    sum,
    parts,
    dial: { split: exceeds(counted, 0) ? split : null, total: counted, cache: hit === null ? null : percentText(hit) },
    cost: costAll === null ? '' : costText(costAll, costGuess, costFloor),
    window: exceeds(max, sum) ? max : 0,
    free: exceeds(max, sum) ? max - sum : 0,
    cells: [
      {
        label: t('dgTokens'),
        value: tokensText(counted),
        sub: exceeds(counted, 0) ? t('dgTokensSub', { out: tokenCountText(output), prompt: tokenCountText(prompt) }) : ''
      },
      {
        label: t('dgCacheHit'),
        value: percentText(hit),
        sub: exceeds(prompt, 0) ? t('dgCacheHitSub', { read: tokenCountText(split.read), prompt: tokenCountText(prompt) }) : ''
      },
      {
        label: t('dgCost'),
        value: costText(costAll, costGuess, costFloor),
        sub: costAll === null ? (exceeds(counted, 0) ? t('dgUnpriced') : t('dgCostNone')) : ''
      },
      {
        label: t('ubContext'),
        value: percent === null ? (exceeds(used, 0) ? `${marked}${tokenCountText(used)}` : '—') : `${marked}${percent}%`,
        sub: percent === null ? '' : t('ubContextSub', { used: tokenCountText(used), max: tokenCountText(max) })
      },
      {
        label: t('ubSpeed'),
        value: speed,
        sub: exceeds(latency, 0) ? t('ubSpeedSub', { latency: latencyText(latency * 1000) }) : ''
      },
      {
        label: t('ubTtft'),
        value: ttft,
        sub: exceeds(turns.length, 1) ? t('ubTtftAvg', { avg: latencyText(mean), count: turns.length }) : ''
      }
    ]
  }
}

// How many layers sit above a lane: the longest chain of lanes it waits on. A loop in the edges stops the walk.
function dagLayer(id, parents, memo, trail) {
  if (memo.has(id)) return memo.get(id)
  let depth = 0
  for (const up of parents.get(id) || []) {
    if (trail.has(up)) continue
    depth = Math.max(depth, 1 + dagLayer(up, parents, memo, new Set(trail).add(up)))
  }
  memo.set(id, depth)
  return depth
}

// Every lane below this one, however far down.
function below(id, children) {
  const seen = new Set()
  const walk = function (at) {
    for (const next of children.get(at) || []) {
      if (seen.has(next)) continue
      seen.add(next)
      walk(next)
    }
  }
  walk(id)
  return seen
}

// The lane ids a list of titles names (the backend names a topology's lanes by title); a title two lanes share goes
// to the first lane, then the next.
function idsForTitles(lanes, titles) {
  const used = new Map()
  return titles
    .map(function (title) {
      const key = safeText(title)
      const taken = used.get(key) || 0
      used.set(key, taken + 1)
      const same = lanes.filter(function (lane) {
        return lane.title === key
      })
      return same[taken] ? same[taken].id : ''
    })
    .filter(Boolean)
}

// The dependency edges another chain of dependencies already implies (a to c where a to b to c stands), as `from.to`
// keys. A repair or an extend edge only says where a node came from, so it neither implies nor is implied.
function impliedEdges(edges) {
  const next = new Map()
  edges.forEach(function (edge) {
    if (edge.kind === 'depends_on') next.set(edge.from, (next.get(edge.from) || []).concat([edge.to]))
  })
  function reaches(from, to) {
    const seen = new Set()
    const stack = [from]
    while (stack.length) {
      const at = stack.pop()
      for (const step of next.get(at) || []) {
        if (at === from && step === to) continue
        if (step === to) return true
        if (!seen.has(step)) {
          seen.add(step)
          stack.push(step)
        }
      }
    }
    return false
  }
  return edges
    .filter(function (edge) {
      return edge.kind === 'depends_on' && reaches(edge.from, edge.to)
    })
    .map(function (edge) {
      return `${edge.from}.${edge.to}`
    })
}

// The model of any active graph. Only a dag-ulw run carries `dag_topology`;
// without it the path and the bottlenecks stay empty.
export function dagModel(graph) {
  const topology = graph && graph.dag_topology && typeof graph.dag_topology === 'object' ? graph.dag_topology : null
  if (!graph || graph.status !== 'active') return null
  const records = lanesOf(graph)
  if (!records.length) return null
  // A lane the backend marked `outside_dag` (a ledger child no node of the drawn run bound) is not part of the run:
  // it joins no layer and no edge, and is drawn under its own Outside DAG block below the layers.
  const inside = records.filter(function (record) {
    return record.outside_dag !== true
  })
  const outsideRecords = records.filter(function (record) {
    return record.outside_dag === true
  })
  const ids = new Set(
    inside.map(function (record) {
      return safeText(record.id)
    })
  )
  const edges = []
  const taken = new Set()
  const parents = new Map()
  const children = new Map()
  for (const edge of rows(graph.edges)) {
    const from = safeText(edge.from)
    const to = safeText(edge.to)
    const key = `${from}|${to}`
    if (!ids.has(from) || !ids.has(to) || from === to || taken.has(key)) continue
    taken.add(key)
    // `elided`: the reader cut the lanes between the two, so the edge stands for a path, drawn as implied.
    edges.push(edge.elided === true ? { from, to, kind: safeText(edge.kind), elided: true } : { from, to, kind: safeText(edge.kind) })
    parents.set(to, (parents.get(to) || []).concat([from]))
    children.set(from, (children.get(from) || []).concat([to]))
  }
  const memo = new Map()
  // A graph the reader cut (`layer_hidden`) numbers each lane's layer itself: its parents may be among the cut.
  // Only a layer that lost lanes has a row, named by its `layer`; `layer_count` is how many layers the run has.
  const hiddenAt = Array.isArray(graph.layer_hidden) ? rows(graph.layer_hidden) : null
  const hiddenRow = {}
  rows(graph.layer_hidden).forEach(function (row) {
    if (Number.isInteger(row.layer) && reaches(row.layer, 0)) hiddenRow[row.layer] = row
  })
  const layerCount = hiddenAt && Number.isInteger(graph.layer_count) && exceeds(graph.layer_count, 0) ? graph.layer_count : 0
  const lanes = inside.map(function (record) {
    const id = safeText(record.id)
    const state = humanState(record.state) || 'unknown'
    const model = safeText(record.model).split('/').pop()
    const category = safeText(record.category)
    const origin = safeText(record.dag_origin).split(':')[0]
    return {
      id,
      title: safeText(record.title) || id,
      state,
      glyph: laneMark(state).glyph,
      word: stateWord(state),
      status: safeText(record.status),
      tone: segmentTone(`status:${state}`),
      border: segmentTone(`node:${state}`),
      category: category === '?' ? '' : category,
      model: model === '?' ? '' : model,
      effort: safeText(record.effort),
      role: safeText(record.role),
      origin: origin === 'repair' || origin === 'extend' ? origin : '',
      waits: Number.isInteger(record.waits_on) ? record.waits_on : 0,
      elapsed: Number.isFinite(record.elapsed_seconds) ? record.elapsed_seconds : null,
      ended: Number.isFinite(record.ended_at) ? record.ended_at : null,
      session: safeText(record.session_tail),
      summary: longText(record.summary),
      unchecked: record.handoff_checked === false,
      usage: laneUsage(record),
      layer: hiddenAt && Number.isInteger(record.layer) && reaches(record.layer, 0) ? record.layer : dagLayer(id, parents, memo, new Set([id])),
      parents: parents.get(id) || [],
      children: children.get(id) || [],
      blocks: below(id, children).size
    }
  })
  // The outside lanes: the same card fields as a run lane, minus what only the run gives (layer, parents, children).
  const outside = outsideRecords.map(function (record) {
    const id = safeText(record.id)
    const state = humanState(record.state) || 'unknown'
    const model = safeText(record.model).split('/').pop()
    const category = safeText(record.category)
    return {
      id,
      title: safeText(record.title) || id,
      state,
      glyph: laneMark(state).glyph,
      word: stateWord(state),
      status: safeText(record.status),
      tone: segmentTone(`status:${state}`),
      border: segmentTone(`node:${state}`),
      category: category === '?' ? '' : category,
      model: model === '?' ? '' : model,
      effort: safeText(record.effort),
      role: safeText(record.role),
      origin: '',
      outside: true,
      waits: Number.isInteger(record.waits_on) ? record.waits_on : 0,
      elapsed: Number.isFinite(record.elapsed_seconds) ? record.elapsed_seconds : null,
      ended: Number.isFinite(record.ended_at) ? record.ended_at : null,
      session: safeText(record.session_tail),
      summary: longText(record.summary),
      unchecked: record.handoff_checked === false,
      usage: laneUsage(record),
      layer: null,
      parents: [],
      children: [],
      blocks: 0
    }
  })
  const index = {}
  lanes.forEach(function (lane) {
    index[lane.id] = lane
  })
  outside.forEach(function (lane) {
    index[lane.id] = lane
  })
  // The figures a card pane reports — per-model usage, totals, cost, elapsed time — are the lanes' own, the
  // outside ones included: separation is where a lane draws, never which lanes the aggregates count.
  const all = lanes.concat(outside)
  const depth = lanes.reduce(
    function (most, lane) {
      return Math.max(most, lane.layer)
    },
    layerCount - 1
  )
  const layers = []
  for (let at = 0; reaches(depth, at); at += 1) {
    layers.push(
      lanes
        .filter(function (lane) {
          return lane.layer === at
        })
        .map(function (lane) {
          return lane.id
        })
    )
  }
  const byModel = new Map()
  all.forEach(function (lane) {
    if (lane.model) byModel.set(lane.model, (byModel.get(lane.model) || []).concat([lane]))
  })
  const models = Array.from(byModel, function (entry) {
    return {
      model: entry[0],
      count: entry[1].length,
      total: sumUsage(
        entry[1].map(function (lane) {
          return lane.usage
        })
      )
    }
  }).sort(function (a, b) {
    return allTokens(b.total) - allTokens(a.total)
  })
  const bottlenecks = []
  rows(topology && topology.bottlenecks).forEach(function (row) {
    const id = idsForTitles(lanes, [row[0]])[0]
    if (id) bottlenecks.push({ id, blocks: Number(row[1]) || 0 })
  })
  return {
    name: safeText(graph.name),
    lanes,
    outside,
    index,
    layers,
    edges,
    implied: impliedEdges(edges),
    models,
    bottlenecks,
    path: idsForTitles(lanes, topology && Array.isArray(topology.critical_path) ? topology.critical_path : []),
    total: sumUsage(
      all.map(function (lane) {
        return lane.usage
      })
    ),
    seconds: all.reduce(function (sum, lane) {
      return sum + (lane.elapsed || 0)
    }, 0),
    timed: countOf(all, function (lane) {
      return lane.elapsed !== null
    }),
    all,
    hidden: Number(graph.hidden_nodes) || 0,
    // Per layer, the lanes the reader left out and their states; null where it cut nothing by layer.
    hiddenAt: hiddenAt
      ? layers.map(function (ids, at) {
          const row = hiddenRow[at] || {}
          return { count: Number(row.count) || 0, states: row.states && typeof row.states === 'object' ? row.states : {} }
        })
      : null
  }
}

const RUNTIME_SETTLED = new Set(['completed', 'already_completed', 'dry_run_planned'])

// The runtime graph (`payload.graph`, a fanout's units as the runtime store
// records them) in the delegation graph's shape, so it is drawn as cards like
// every other graph: each unit a lane in its own state word, an edge from each
// unit it waits on. Null unless the reader calls it active.
export function runtimeGraph(graph) {
  if (!graph || graph.status !== 'active') return null
  const records = rows(graph.nodes)
  const ids = new Set(
    records.map(function (record) {
      return safeText(record.node_id)
    })
  )
  const nodes = records.map(function (record) {
    const raw = safeText(record.unit_state) || safeText(record.state)
    const state = record.unit_state
      ? 'stuck'
      : record.in_frontier
        ? 'running'
        : raw === 'blocked' || raw === 'blocked_by_dependency'
          ? 'waiting'
          : GRAPH_FAILED.has(raw)
            ? 'failed'
            : RUNTIME_SETTLED.has(raw)
              ? 'done'
              : 'waiting'
    const id = safeText(record.node_id)
    return { id, kind: 'lane', title: id, state, status: raw, summary: graphNodeView(record).detail }
  })
  const edges = records.flatMap(function (record) {
    const to = safeText(record.node_id)
    return (Array.isArray(record.blocked_by) ? record.blocked_by : [])
      .map(safeText)
      .filter(function (from) {
        return ids.has(from)
      })
      .map(function (from) {
        return { from, to, kind: 'depends_on' }
      })
  })
  return { status: 'active', source: 'runtime', name: safeText(graph.name) || t('graphRuntimeName'), nodes, edges, hidden_nodes: graph.hidden_nodes }
}

// The graph the DAG section draws: the delegation graph while the reader calls
// it active (a verified fanout is drawn inside it), else the runtime graph. A
// pane that `named` its chat draws that chat's work alone: the runtime graph is
// the home's, whichever session or command started it.
export function sectionGraph(payload, named) {
  const graph = payload && payload.delegation_graph
  if (graph && graph.status === 'active' && (lanesOf(graph).length || graph.counts_only)) return graph
  return named ? null : runtimeGraph(payload && payload.graph)
}

// What the card line under a lane's route says: a waiting lane the lanes it waits on, any other its state, time and output.
// Running and done read from the glyph and its colour; every other state keeps its word.
const GLYPH_SAYS = new Set(['running', 'done', 'completed'])

function quietWord(state, word) {
  return GLYPH_SAYS.has(state) ? '' : word
}

export function laneStatus(lane) {
  if (lane.state === 'waiting' && exceeds(lane.waits, 0)) return `${lane.glyph} ${t('dgWaitsOn', { count: lane.waits })}`
  const time = lane.elapsed === null ? '' : elapsedText(lane.elapsed)
  const output = exceeds(lane.usage.output, 0) ? `↓${tokensText(lane.usage.output)}` : ''
  return [[lane.glyph, quietWord(lane.state, lane.word), time].filter(Boolean).join(' '), output].filter(Boolean).join(' · ')
}

// ---------------------------------------------------------------------------
// Folding a DAG by layer. A folded layer is one chip in the place of its
// cards, its edges drawn to the chip. The mode picks which layers fold; a
// layer the person opened or folded by hand keeps that until the mode
// changes, and the open lane's layer is always open.
// ---------------------------------------------------------------------------

export const FOLD_MODES = ['auto', 'active', 'open', 'closed']
// ponytail: below this many lanes `auto` folds nothing; a small run reads whole. Raise it if small runs feel cramped.
export const AUTO_FOLD_MIN_LANES = 9
// How many layers past the work in hand `auto` keeps open; the rest wait folded.
export const AUTO_LOOKAHEAD = 2
const ACTIVE_STATES = new Set(['running', 'dispatched', 'stuck', 'failed', 'interrupted'])
const LAYER_STATE_ORDER = ['running', 'stuck', 'failed', 'interrupted', 'dispatched', 'waiting', 'unknown', 'done']

// One layer's lanes counted by state, and the state the folded chip is drawn in: the most pressing one it holds.
export function layerSummary(dag, at) {
  const lanes = (dag.layers[at] || []).map(function (id) {
    return dag.index[id]
  })
  const states = {}
  lanes.forEach(function (lane) {
    states[lane.state] = (states[lane.state] || 0) + 1
  })
  const cut = layerHidden(dag, at)
  Object.keys(cut.states).forEach(function (raw) {
    const word = humanState(raw) || 'unknown'
    states[word] = (states[word] || 0) + (Number(cut.states[raw]) || 0)
  })
  const state = LAYER_STATE_ORDER.find(function (word) {
    return own(states, word)
  }) || 'unknown'
  return { layer: at, count: lanes.length + cut.count, states, state, ids: dag.layers[at] || [], hidden: cut.count }
}

// The lanes the reader left out of one layer.
function layerHidden(dag, at) {
  return (dag.hiddenAt && dag.hiddenAt[at]) || { count: 0, states: {} }
}

function layerSettled(dag, at) {
  const states = layerSummary(dag, at).states
  return Object.keys(states).every(function (word) {
    return word === 'done'
  })
}

function layerActive(dag, at) {
  const states = layerSummary(dag, at).states
  return Object.keys(states).some(function (word) {
    return ACTIVE_STATES.has(word)
  })
}

// The layers drawn folded: the mode's choice, then the person's own per layer, then the open lane's layer opened.
export function foldedLayers(dag, mode, overrides, pick) {
  const folded = new Set()
  const active = dag.layers
    .map(function (ids, at) {
      return layerActive(dag, at) ? at : -1
    })
    .filter(function (at) {
      return reaches(at, 0)
    })
  // With nothing active, the first layer that has not finished is the one to watch.
  const next = dag.layers.findIndex(function (ids, at) {
    return !layerSettled(dag, at)
  })
  // The furthest layer with work in hand; `auto` keeps a few layers past it open and folds what lies beyond.
  const frontier = active.length ? active[active.length - 1] : next
  const big = exceeds(dag.lanes.length + dag.hidden, AUTO_FOLD_MIN_LANES - 1)
  // `active` focuses the work in hand with the layer feeding it and the layer it feeds; with none, the next layer.
  const focus = active.length ? active : reaches(next, 0) ? [next] : []
  const near = function (at) {
    return focus.some(function (hot) {
      return reaches(1, Math.abs(hot - at))
    })
  }
  dag.layers.forEach(function (ids, at) {
    let fold = false
    // Folding all still leaves the work in hand open: running, and returned to be checked.
    if (mode === 'closed') fold = active.indexOf(at) === -1
    else if (mode === 'active') fold = !near(at)
    else if (mode === 'auto') fold = big && (layerSettled(dag, at) || (reaches(frontier, 0) && exceeds(at, frontier + AUTO_LOOKAHEAD)))
    if (overrides && own(overrides, String(at))) fold = !overrides[String(at)]
    if (fold) folded.add(at)
  })
  const picked = pick && dag.index[pick]
  if (picked) folded.delete(picked.layer)
  return folded
}

// The lane ids a highlight keeps lit: a model's lanes, or the critical path; null where nothing is highlighted.
export function markedLanes(dag, mark) {
  if (!mark) return null
  if (mark.kind === 'path') return dag.path
  return dag.lanes
    .filter(function (lane) {
      return lane.model === mark.value
    })
    .map(function (lane) {
      return lane.id
    })
}

// ---------------------------------------------------------------------------
// The DAG page's model: the runs `/runs` lists (`omh_desktop_runs/v1`) and one
// run in full from `/run` (`omh_desktop_run/v1`), as `desktop_runs.py` builds
// them. Nothing is worked out here that the backend did not send, beyond
// putting live runs first, counting, and laying a run's nodes out as the graph
// the pane's own view draws.
// ---------------------------------------------------------------------------

// A run that is not over: still moving, held by the person, or waiting on a repair. `unavailable` (its ledger was
// pruned) is not one: nothing vouches that it moves.
const LIVE_RUN_STATES = new Set(['running', 'paused', 'needs_repair'])
// A run's state (`dag_run.run_state`) as the lane state whose glyph and colour its row takes.
const RUN_STATE_LANES = { running: 'running', paused: 'waiting', needs_repair: 'stuck', stopped: 'failed', cancelled: 'interrupted', done: 'done' }
// The backend's own cuts (`desktop_runs.GOAL_CHARS`, `SUMMARY_CHARS`), longer than `safeText` keeps.
const GOAL_CHARS = 240
const SUMMARY_CHARS = 200

function stamp(value) {
  return Number.isFinite(value) && exceeds(value, 0) ? value : null
}

function wholeCount(value) {
  return Number.isInteger(value) && reaches(value, 0) ? value : 0
}

// Truncating or filtering a stored id can produce another chat's id.
function storedSession(value) {
  return typeof value === 'string' && value === sanitizeText(value) ? value : ''
}

// One run as its row and the page's head read it.
export function runEntry(raw) {
  const counts = raw.counts && typeof raw.counts === 'object' ? raw.counts : {}
  const state = safeText(raw.state)
  const lane = own(RUN_STATE_LANES, state) ? RUN_STATE_LANES[state] : 'unknown'
  const run = safeText(raw.run)
  return {
    key: safeText(raw.key),
    run,
    title: safeText(raw.title) || run,
    goal: sanitizeText(raw.goal).slice(0, GOAL_CHARS),
    state,
    live: LIVE_RUN_STATES.has(state),
    glyph: laneMark(lane).glyph,
    tone: segmentTone(`status:${lane}`),
    word: stateWord(state) || '?',
    session: storedSession(raw.session),
    counts: {
      total: wholeCount(counts.total),
      done: wholeCount(counts.done),
      running: wholeCount(counts.running),
      out: wholeCount(counts.out),
      failed: wholeCount(counts.failed),
      parked: wholeCount(counts.parked),
      waiting: wholeCount(counts.waiting)
    },
    started: stamp(raw.started),
    updated: stamp(raw.updated),
    ended: stamp(raw.ended),
    verdict: safeText(raw.verdict)
  }
}

// The list: live runs first, then the earlier ones, each group in the order the backend sent (newest change first).
export function runsModel(payload) {
  const entries = rows(payload && payload.runs)
    .map(runEntry)
    .filter(function (entry) {
      return entry.key && entry.run
    })
  return {
    live: entries.filter(function (entry) {
      return entry.live
    }),
    earlier: entries.filter(function (entry) {
      return !entry.live
    }),
    truncated: !!payload && payload.truncated === true
  }
}

// Whether any listed run is moving now: the list is read faster while one is.
export function runsBusy(payload) {
  return rows(payload && payload.runs).some(function (item) {
    return item.state === 'running'
  })
}

// Only a fresh visit chooses the first run. A stale link must not silently select a different run or chat.
export function pickedRun(model, want) {
  const all = model.live.concat(model.earlier)
  const asked = want || {}
  if (!asked.key && !asked.session && !asked.run) return all[0] || null
  if (!asked.key && !asked.session) return null
  return all.find(function (entry) {
    if (asked.key && (entry.key !== asked.key || !asked.run)) return false
    if (asked.session && entry.session !== asked.session) return false
    return !asked.run || entry.run === asked.run
  }) || null
}

// The newest live run of one chat, for its row's chip; null where the chat has none.
export function liveRunOf(payload, sessionId) {
  if (!sessionId) return null
  const raw = rows(payload && payload.runs).find(function (item) {
    return item.session === sessionId && LIVE_RUN_STATES.has(item.state)
  })
  return raw ? runEntry(raw) : null
}

// `4m`, `2h`, `3d`: how long ago, at the grain a list row needs.
export function agoText(seconds) {
  if (!Number.isFinite(seconds)) return ''
  const past = Math.max(0, Math.floor(seconds))
  if (exceeds(60, past)) return `${past}s`
  if (exceeds(3600, past)) return `${Math.floor(past / 60)}m`
  if (exceeds(86400, past)) return `${Math.floor(past / 3600)}h`
  return `${Math.floor(past / 86400)}d`
}

// A row's last cell: how long a live run has been going, how long ago an earlier one ended (or last changed).
export function runWhen(entry, now) {
  if (entry.live) return entry.started === null ? '' : agoText(now - entry.started)
  const at = entry.ended === null ? entry.updated : entry.ended
  return at === null ? '' : t('pgAgo', { time: agoText(now - at) })
}

// A dag node's derived state (`dag_run.derive`) as the lane state its card is drawn in and the word beside it:
// `delegation_graph._DAG_VIEW`, held equal by tests/test_desktop_half.py. A superseded node is not drawn.
export const RUN_NODE_VIEW = {
  accepted: ['done', 'accepted'],
  repaired: ['done', 'repaired'],
  carried: ['done', 'carried'],
  failed: ['failed', 'failed'],
  blocked: ['failed', 'blocked'],
  handed_out: ['dispatched', 'handed out'],
  running: ['running', 'running'],
  returned: ['dispatched', 'returned'],
  ready: ['waiting', 'ready'],
  waiting: ['waiting', 'waiting'],
  held: ['waiting', 'held'],
  cancelled: ['interrupted', 'cancelled'],
  interrupted: ['interrupted', 'stopped'],
  parked: ['waiting', 'parked']
}
const SATISFIED_NODE_STATES = new Set(['accepted', 'repaired', 'carried'])
// The run states in which a held node may still run by itself (`delegation_graph.DAG_OPEN_STATES`).
const MOVING_RUN_STATES = new Set(['running', 'paused'])

function nodeDeps(record) {
  return (Array.isArray(record.deps) ? record.deps : []).map(safeText).filter(Boolean)
}

// One run's nodes in the delegation graph's shape, so `dagModel` lays them out and the pane's view draws them: a
// lane a node, an edge a dependency. `/run` sends no usage and no child clock, so the cards carry neither. Null
// where the answer holds no run.
export function runGraph(detail) {
  const run = detail && detail.run && typeof detail.run === 'object' ? detail.run : null
  if (!run) return null
  const records = rows(detail.nodes).filter(function (record) {
    return safeText(record.id) && record.state !== 'superseded'
  })
  const stateOf = {}
  records.forEach(function (record) {
    stateOf[safeText(record.id)] = safeText(record.state)
  })
  const moving = MOVING_RUN_STATES.has(safeText(run.state))
  const nodes = []
  const edges = []
  records.forEach(function (record) {
    const id = safeText(record.id)
    const raw = stateOf[id]
    const view = own(RUN_NODE_VIEW, raw) ? RUN_NODE_VIEW[raw] : ['unknown', raw]
    const deps = nodeDeps(record).filter(function (dep) {
      return own(stateOf, dep)
    })
    const attempts = rows(record.attempts)
    nodes.push({
      id,
      kind: 'lane',
      title: safeText(record.label) || id,
      // A held node of a run that is not moving will not run by itself (`delegation_graph._add_dag_nodes`).
      state: raw === 'held' && !moving ? 'interrupted' : view[0],
      status: view[1],
      category: safeText(record.category),
      model: safeText(record.model),
      role: safeText(record.role),
      dag_origin: safeText(record.origin),
      waits_on:
        raw === 'waiting'
          ? countOf(deps, function (dep) {
              return !SATISFIED_NODE_STATES.has(stateOf[dep])
            })
          : 0,
      summary: attempts.length ? attempts[attempts.length - 1].summary : ''
    })
    deps.forEach(function (from) {
      edges.push({ from, to: id, kind: 'depends_on' })
    })
  })
  return { status: 'active', source: 'dag_run', name: safeText(run.title) || safeText(run.run), nodes, edges }
}

// The nodes of a run an older repair group left behind: the backend sends them, the graph does not draw them.
export function supersededCount(detail) {
  return countOf(rows(detail && detail.nodes), function (record) {
    return record.state === 'superseded'
  })
}

// C0 and C1 controls except tab and newline, and the bidi controls that reorder what a reader sees: the backend drops
// them from a handoff (`desktop_runs._DROPPED`), and so does the page, whatever answered.
const HANDOFF_CONTROLS = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g

// A handoff as written, lines kept: text a child wrote, shown as text and never as markup.
export function handoffText(value) {
  return String(value ?? '')
    .replace(ESCAPE_SEQUENCE, '')
    .replace(HANDOFF_CONTROLS, '')
}

// An address the page may hand to the host's external-link door: one the URL parser reads as `https:` with no
// credentials in it. `label` is its host and path, what the link shows. Null for anything else.
export function safeLink(value) {
  if (typeof value !== 'string') return null
  try {
    const url = new URL(value)
    if (url.protocol !== 'https:' || url.username || url.password) return null
    return { href: url.href, label: `${url.host}${url.pathname}` }
  } catch (error) {
    return null
  }
}

function parkView(raw) {
  const park = raw && typeof raw === 'object' ? raw : null
  if (!park) return null
  return {
    handle: sanitizeText(park.handle).slice(0, 120),
    wakeAt: stamp(park.wake_at),
    wakeAsked: stamp(park.wake_asked),
    parksLeft: Number.isInteger(park.parks_left) ? park.parks_left : null
  }
}

// One node of a run as the page's detail reads it: every attempt, the park, the handoff and the links.
export function runNodeView(record) {
  const handoff = record.handoff && typeof record.handoff === 'object' ? record.handoff : {}
  const id = safeText(record.id)
  return {
    id,
    label: safeText(record.label) || id,
    state: safeText(record.state),
    role: safeText(record.role),
    category: safeText(record.category),
    model: safeText(record.model),
    provider: safeText(record.provider),
    route: safeText(record.route),
    routeWhy: safeText(record.route_why),
    childSession: storedSession(record.child_session),
    attempts: rows(record.attempts).map(function (attempt, index) {
      return {
        n: Number.isInteger(attempt.n) && exceeds(attempt.n, 0) ? attempt.n : index + 1,
        state: safeText(attempt.state) || 'open',
        started: stamp(attempt.started),
        ended: stamp(attempt.ended),
        workspace: sanitizeText(attempt.workspace).slice(0, 1024),
        summary: sanitizeText(attempt.summary).slice(0, SUMMARY_CHARS),
        parked: parkView(attempt.parked)
      }
    }),
    parked: parkView(record.parked),
    handoff: { text: handoffText(handoff.text), truncated: handoff.truncated === true, present: handoff.present === true },
    // A link is one only where it passes `safeLink`; anything else the backend sent is shown as plain text.
    links: rows(record.links).map(function (link) {
      return { text: sanitizeText(link.url).slice(0, SUMMARY_CHARS), kind: safeText(link.kind), link: safeLink(link.url) }
    })
  }
}

// The verdict's reason codes (`dag_run.goal_verdict`), each as words: `criteria_unmet:api,docs` reads
// `criteria unmet: api,docs`.
export function verdictReasons(raw, verdict) {
  return (Array.isArray(raw) ? raw : [])
    .map(function (code) {
      const text = safeText(code)
      const colon = text.indexOf(':')
      if (colon === -1) return text === verdict ? '' : humanState(text)
      // What follows the colon is a list of ids the backend joins with a bare comma: one space after each.
      const named = text
        .slice(colon + 1)
        .split(',')
        .map(function (part) {
          return part.trim()
        })
        .filter(Boolean)
        .join(', ')
      // Beside the verdict's own word, a reason that opens with the same word says only what follows it.
      return text.slice(0, colon) === verdict ? named : `${humanState(text.slice(0, colon))}: ${named}`
    })
    .filter(Boolean)
}

// ---------------------------------------------------------------------------
// What the pane and the status item render from one poll: the payload when
// the reader answered, otherwise the one state the surface must say. A
// transport failure keeps the last payload on screen under a quiet notice.
// ---------------------------------------------------------------------------

function errorText(error) {
  return error.message || String(error)
}

export function paneModel({ gateway, data, error }) {
  if (gateway !== 'open') {
    return { payload: null, status: t('stateGateway', { state: gatewayWord(gateway) }), notice: '', loading: false }
  }
  if (data && data.error) {
    return { payload: null, status: t('stateReaderError'), notice: t('noticeBackend', { message: data.error }), loading: false }
  }
  if (error) {
    return { payload: data || null, status: data ? '' : t('stateUnavailable'), notice: t('noticeBackend', { message: errorText(error) }), loading: false }
  }
  if (!data) {
    return { payload: null, status: '', notice: '', loading: true }
  }
  return { payload: data, status: '', notice: '', loading: false }
}

export function paneVersion(payload) {
  const version = safeText(payload.version)
  if (version && version !== 'unknown') return version
  const bundle = payload.plugin && safeText(payload.plugin.version)
  return bundle && bundle !== 'unknown' ? bundle : 'dev'
}

// At most two self-describing segments after the `OMH` brand: what runs,
// what is blocked, then an OMH-held plan's `plan d/t`; `idle` (or the
// header's phrase) when none applies. A plan Hermes' todo_list holds is
// never counted here: Desktop's composer already counts it.
export function statusSegments(payload) {
  const segments = countSegments(tallyCounts(agentTally(payload)))
  const todo = payload.todo || {}
  if (omhHeldPlan(todo)) {
    const counts = todo.counts || {}
    segments.push({ text: t('statusPlan', { done: Number(counts.done) || 0, total: Number(counts.total) || 0 }), tone: 'tertiary' })
  }
  if (!segments.length) segments.push({ text: stateSummary(payload), tone: stateTone(payload) === 'accent' ? 'accent' : 'muted' })
  return segments.slice(0, 2)
}

// The status detail as its lines: the brand and version, the counts (one line), then the plan. Kept as a list so a
// title or a count holding ` · ` is never split into two lines; `statusDetail` joins it for the one-line notice.
function statusParts(payload) {
  const tally = agentTally(payload)
  const counts = [
    tally.running ? t('stateRunning', { count: tally.running }) : '',
    tally.failed ? t('stateFailed', { count: tally.failed }) : '',
    tally.blocked ? t('stateBlocked', { count: tally.blocked }) : '',
    tally.done ? t('stateDone', { count: tally.done }) : ''
  ].filter(Boolean)
  const parts = [`${t('brand')} ${paneVersion(payload)}`, counts.length ? counts.join(' · ') : stateSummary(payload)]
  const todo = payload.todo || {}
  const title = safeText(todo.title) || t('untitled')
  const planCounts = todo.counts || {}
  if (todo.source === NATIVE_TODO_SOURCE && (todo.status === 'established' || todo.status === 'all_done')) {
    parts.push(t('detailPlanNative'))
  } else if (todo.status === 'established') {
    parts.push(t('detailPlan', { title, done: Number(planCounts.done) || 0, total: Number(planCounts.total) || 0 }))
  } else if (todo.status === 'all_done') {
    parts.push(t('detailPlanFinished', { title }))
  }
  return parts
}

function statusDetail(payload) {
  return statusParts(payload).join(' · ')
}

// The status line's card: the brand and version as its head, the rest of the detail a line each.
function statusCard(parts) {
  return {
    title: parts[0],
    body: exceeds(parts.length, 1)
      ? div(
          'omh-pane-tip-list',
          parts.slice(1).map(function (part, index) {
            return div('omh-pane-tip-line', part, `p${index}`)
          }),
          'parts'
        )
      : null
  }
}

// The status-bar item: the brand and its segments; the detail rides the
// tooltip. Nothing at all while the reader has not answered and nothing
// failed, the way the Kanban count stays out of the bar when idle.
export function statusItem({ gateway, data, error }) {
  if (gateway !== 'open') return null
  if (data && data.error) {
    return { segments: [{ text: t('stateReaderError'), tone: 'muted' }], detail: t('noticeBackend', { message: data.error }) }
  }
  if (!data) {
    return error ? { segments: [{ text: t('stateUnavailable'), tone: 'muted' }], detail: t('noticeBackend', { message: errorText(error) }) } : null
  }
  return { segments: statusSegments(data), detail: statusDetail(data), parts: statusParts(data) }
}

// ---------------------------------------------------------------------------
// Rows: ROUTES and the fanout DAG.
// ---------------------------------------------------------------------------

// An absolute path in an action title spends the whole line on directories
// nobody reads; the title keeps the path's last two segments behind `…/`,
// and the tooltip keeps the full sentence.
export function collapsePaths(text) {
  return String(text)
    .split(' ')
    .map(function (token) {
      if (!token.startsWith('/') || exceeds(25, token.length)) return token
      const segments = token.split('/').filter(Boolean)
      return exceeds(segments.length, 1) ? `…/${segments.slice(-2).join('/')}` : token
    })
    .join(' ')
}

// The figures a row draws -- state, elapsed -- and the ones it keeps for the
// tooltip (tokens, cost, fallback, rate, cache, ctx, turn), from the same
// row fields the TUI reads. A board row shows the board's own status word,
// coloured by that word rather than by the row's verdict.
export function rowFigures(row, extraSeconds) {
  const board = safeText(row.lane_backend) === 'kanban'
  const verdict = safeText(row.state) || 'running'
  const state = humanState(board ? safeText(row.native_status) || verdict : verdict)
  const running = isRunningRow(row)
  const elapsedSeconds = running ? (row.elapsed_seconds || 0) + extraSeconds : row.elapsed_seconds
  const elapsed = verdict === 'queued' ? '' : elapsedText(elapsedSeconds) || '0s'
  const tokens = tokenCountText(row.tokens)
  const extras = []
  if (Number.isFinite(row.fallback_count) && exceeds(row.fallback_count, 0)) extras.push(t('rowFallback', { count: row.fallback_count }))
  if (Number.isFinite(row.tokens_per_second)) extras.push(t('rowTokensPerSecond', { count: Math.round(row.tokens_per_second) }))
  if (Number.isFinite(row.cache_hit_percentage)) extras.push(t('rowCache', { percent: row.cache_hit_percentage }))
  if (Number.isFinite(row.context_percentage)) extras.push(t('rowContext', { percent: row.context_percentage }))
  const turn = Number.isFinite(row.turn_count) ? t('rowTurn', { count: row.turn_count }) : ''
  const tools = Number.isFinite(row.tool_count) ? t('rowTools', { count: row.tool_count }) : ''
  const turnTools = turn && tools ? t('rowTurnTools', { turn, tools }) : turn || tools
  if (turnTools) extras.push(turnTools)
  return { state: quietWord(humanState(state), stateWord(state)), stateTone: wordTone(state), elapsed, tokens: tokens ? t('rowTokens', { count: tokens }) : '', cost: costSegmentText(row), extras }
}

// The row's glyph follows its verdict: a spinner in the accent while it
// runs, yellow when blocked or stale, red when failed, grey when done.
export function rowMark(row) {
  const state = safeText(row.state) || 'running'
  if (state === 'failed') return { glyph: '▲', tone: 'error', spinning: false }
  if (state === 'blocked') return { glyph: '▲', tone: 'warn', spinning: false }
  if (state === 'stale') return { glyph: '!', tone: 'warn', spinning: false }
  if (state === 'done') return { glyph: '✓', tone: 'muted', spinning: false }
  if (state === 'queued') return { glyph: '·', tone: 'muted', spinning: false }
  return { glyph: '', tone: 'accent', spinning: true }
}

const GRAPH_SUCCESS = new Set(['completed', 'already_completed', 'dry_run_planned'])
const GRAPH_FAILED = new Set([
  'capability_snapshot_invalid',
  'modality_unknown',
  'modality_unsupported',
  'modality_transformation_unobserved',
  'failed',
  'executor_not_ready',
  'unsupported_for_local_dispatch',
  'worktree_failed',
  'not_selected',
  'interrupted',
  'model_choice_required'
])

export function graphNodeView(nodeRecord) {
  const blockedBy = Array.isArray(nodeRecord.blocked_by) ? nodeRecord.blocked_by.map(safeText).filter(Boolean) : []
  const dispatchState = safeText(nodeRecord.state) || 'unknown'
  const stuckState = safeText(nodeRecord.unit_state)
  const state = stuckState || dispatchState
  const stallSeconds = Number(nodeRecord.stalled_for_seconds) || 0
  const stuckReason = stuckState
    ? [reasonWord(nodeRecord.state_reason), exceeds(stallSeconds, 0) ? t('graphSinceOutput', { age: elapsedText(stallSeconds) }) : ''].filter(Boolean).join(', ')
    : ''
  const waitingOn = blockedBy.length ? t('graphWaitingOn', { nodes: blockedBy.join(' + ') }) : ''
  // A node held by its dependencies says only what it waits on.
  const word = state === 'blocked_by_dependency' && waitingOn ? '' : stateWord(state)
  const detail = [`${word}${stuckReason ? ` (${stuckReason})` : ''}`, waitingOn].filter(Boolean).join(' · ')
  // Held, not failed: yellow, like every other wait in the pane.
  const waiting = state === 'blocked_by_dependency' || state === 'blocked'
  const marker = stuckState ? '!' : nodeRecord.in_frontier ? '●' : waiting ? '○' : GRAPH_FAILED.has(state) ? '▲' : GRAPH_SUCCESS.has(state) ? '✓' : '○'
  const tone = stuckState || waiting ? 'warn' : nodeRecord.in_frontier ? 'accent' : marker === '▲' ? 'error' : marker === '✓' ? 'muted' : 'tertiary'
  const id = safeText(nodeRecord.node_id)
  return { marker, tone, id, detail, text: `${id} · ${detail}` }
}

// ---------------------------------------------------------------------------
// Styles. Prefixed classes only; tokens, not literals. Mono cells name the
// app's bundled 'JetBrains Mono' first (styles.css @font-face), then the
// theme's mono stack, and are kept for ids, model and route names, figures
// and the drawing. One compact layout serves every pane width: a row's long
// cell truncates with an ellipsis (its tooltip holds the whole text) and a
// state word keeps its own fixed cell, so nothing wraps onto a line by
// itself. The TUI's default look (spectrum) arrives as mixed tokens:
// `--omh-edge`, a muted violet for frames, rules and the hover cards' edge;
// `--omh-brand`, a pink for the brand and what is picked; `--omh-label`, a
// peach for section labels and a card's labels; `--omh-run`, the pastel blue
// of what runs; `--omh-bad` and `--omh-warn`, softened red and amber;
// `--omh-lilac` and `--omh-lime` for parts of a whole. Each is mixed from
// Desktop's own colour tokens toward its text colour, so a dark theme reads
// pastel, a light one deeper, and a theme change carries them. Marks in the
// drawing take one opaque grey, `--omh-mark`: a translucent one doubles where
// two box-drawing cells meet and a border reads dotted.
// ---------------------------------------------------------------------------

const MONO = 'var(--omh-mono)'

export const PANE_CSS = `
.omh-pane{display:flex;flex-direction:column;height:100%;min-width:0;container-type:inline-size;font-family:var(--font-sans,var(--dt-font-sans,sans-serif));font-size:12px;line-height:1.4;color:var(--ui-text-primary)}
.omh-pane,.omh-bar,.omh-pane-tip{--omh-text-readable:color-mix(in srgb,var(--ui-text-secondary),var(--ui-text-tertiary));--omh-warn:color-mix(in srgb,var(--ui-yellow) 72%,var(--ui-text-primary));--omh-edge:color-mix(in srgb,var(--ui-purple) 55%,var(--background));--omh-brand:color-mix(in srgb,color-mix(in srgb,var(--ui-red) 60%,var(--ui-purple)) 85%,var(--ui-text-primary));--omh-label:color-mix(in srgb,var(--ui-orange) 65%,var(--ui-text-primary));--omh-run:color-mix(in srgb,var(--ui-blue) 60%,var(--ui-text-primary));--omh-bad:color-mix(in srgb,var(--ui-red) 80%,var(--ui-text-primary));--omh-lilac:color-mix(in srgb,var(--ui-purple) 60%,var(--ui-text-primary));--omh-lime:color-mix(in srgb,color-mix(in srgb,var(--ui-green) 50%,var(--ui-yellow)) 75%,var(--ui-text-primary));--omh-row-hover:var(--ui-row-hover-background,var(--chrome-action-hover));--omh-row-active:var(--ui-row-active-background,var(--chrome-action-hover));--omh-mark:color-mix(in srgb,var(--ui-base) 50%,var(--background));--omh-ok:color-mix(in srgb,var(--ui-green) 75%,var(--ui-text-primary));--omh-mono:'JetBrains Mono',var(--font-mono,var(--dt-font-mono,monospace));--omh-pick:var(--omh-brand);--omh-r-pill:999px;--omh-r-card:8px;--omh-r-row:6px;--omh-r-ctl:4px;--omh-r-node:var(--radius-sm,2px);--omh-box-edge:color-mix(in srgb,var(--omh-edge) 55%,transparent);--omh-box-fill:color-mix(in srgb,var(--omh-brand) 5%,var(--ui-bg-card,transparent))}
.omh-pane-mono{font-family:${MONO};font-variant-numeric:tabular-nums}
.omh-pane-head{display:flex;align-items:center;gap:8px;height:28px;padding:4px 10px 0;min-width:0}
.omh-pane-brand{font-size:13px;font-weight:600;white-space:nowrap;color:var(--omh-brand)}
.omh-pane-state{display:flex;align-items:center;gap:5px;min-width:0;margin-left:auto;padding:1px 8px;border-radius:var(--omh-r-pill);font-size:10.5px;font-weight:500;color:var(--ui-text-secondary);background:color-mix(in srgb,var(--ui-text-primary) 8%,transparent);white-space:nowrap}
.omh-pane-state[data-tone=accent]{color:var(--omh-run);background:color-mix(in srgb,var(--omh-run) 14%,transparent)}
.omh-pane-state[data-tone=warn]{color:var(--omh-warn);background:color-mix(in srgb,var(--omh-warn) 14%,transparent)}
.omh-pane-state[data-tone=error]{color:var(--omh-bad);background:color-mix(in srgb,var(--omh-bad) 12%,transparent)}
.omh-pane-state-text{min-width:0;overflow:hidden;text-overflow:ellipsis}
.omh-pane-state-seg+.omh-pane-state-seg::before{content:'·';margin:0 3px;color:var(--ui-text-quaternary)}
.omh-pane-scope{padding:0 10px 6px;font-size:10.5px;color:var(--omh-text-readable)}
.omh-pane-chips{display:flex;flex-wrap:wrap;gap:4px;padding:0 10px 8px}
.omh-pane-rule{flex:none;border-top:1px solid var(--omh-edge)}
.omh-pane-body{min-height:0;flex:1;overflow-y:auto;overscroll-behavior:contain;padding-bottom:12px}
.omh-pane-sec{padding:2px 0 8px;border-top:1px solid var(--omh-edge)}
.omh-pane-sec:first-child{border-top:0}
.omh-pane-section{display:flex;align-items:center;gap:8px;min-height:24px;margin:2px 4px;padding:0 6px;min-width:0;max-width:640px;box-sizing:border-box;border-radius:var(--omh-r-ctl)}
.omh-pane-section:hover{background:var(--omh-row-hover)}
.omh-pane-section-label{font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.08em;color:var(--omh-label);white-space:nowrap}
.omh-pane-section-title{min-width:0;flex:1;color:var(--ui-text-secondary);overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.omh-pane-section-count{margin-left:auto;font-size:10px;color:var(--omh-text-readable);white-space:nowrap}
.omh-pane-block{padding:0 10px;min-width:0;max-width:640px;box-sizing:border-box}
.omh-pane-bar{height:4px;margin:4px 0 8px;border-radius:2px;background:var(--ui-stroke-tertiary);overflow:hidden}
.omh-pane-bar-fill{height:100%;border-radius:2px;background:var(--omh-run);transition:width .3s}
.omh-pane-bar-fill[data-done=true]{background:var(--omh-ok)}
.omh-pane-phase{display:flex;align-items:center;gap:8px;margin:10px 0 3px;padding:0 2px;font-size:11px;font-weight:600;color:var(--omh-text-readable);min-width:0}
.omh-pane-phase[data-current=true]{color:var(--ui-text-primary)}
.omh-pane-phase-name{min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.omh-pane-phase-count{margin-left:auto;padding:0 6px;border-radius:var(--omh-r-pill);font-size:10px;font-weight:500;line-height:16px;color:var(--ui-text-secondary);background:color-mix(in srgb,var(--ui-text-primary) 8%,transparent)}
.omh-pane-phase[data-current=true] .omh-pane-phase-count{color:var(--omh-run);background:color-mix(in srgb,var(--omh-run) 14%,transparent)}
.omh-pane-phase-items,.omh-pane-plan-items{margin:0 -4px}
.omh-pane-item{position:relative;display:grid;grid-template-columns:14px minmax(0,1fr);gap:0 8px;align-items:start;min-width:0;padding:3px 6px;border-radius:var(--omh-r-row);transition:background-color .15s}
.omh-pane-item:hover{background:var(--omh-row-hover)}
.omh-pane-item[data-state=active]{background:color-mix(in srgb,var(--omh-run) 6%,transparent)}
.omh-pane-item:not(:last-child)::after{content:'';position:absolute;left:12.5px;top:19px;bottom:-5px;width:1px;background:var(--ui-stroke-secondary,var(--ui-stroke-tertiary))}
.omh-pane-item .omh-pane-item-glyph{position:relative;z-index:1;display:grid;place-items:center;box-sizing:border-box;width:14px;height:14px;margin-top:2px;border-radius:50%;font-size:9px;font-weight:700;line-height:1;background:var(--background);box-shadow:inset 0 0 0 1.5px var(--ui-text-quaternary,var(--ui-text-tertiary))}
.omh-pane-item[data-state=pending] .omh-pane-item-glyph{color:transparent}
.omh-pane-item[data-state=done] .omh-pane-item-glyph{color:var(--background);background:var(--omh-ok);box-shadow:none}
.omh-pane-item[data-state=active] .omh-pane-item-glyph{font-size:7px;box-shadow:inset 0 0 0 1.5px currentColor,0 0 0 2px color-mix(in srgb,currentColor 14%,transparent)}
.omh-pane-item[data-state=skipped] .omh-pane-item-glyph{color:var(--omh-text-readable);box-shadow:none;border:1.5px dashed var(--ui-text-tertiary)}
.omh-pane-item-text{min-width:0;font-size:12px;line-height:18px;overflow-wrap:anywhere}
.omh-pane-item-label{color:var(--ui-text-secondary)}
.omh-pane-item[data-state=active] .omh-pane-item-label{font-weight:600;color:var(--ui-text-primary)}
.omh-pane-item[data-state=done] .omh-pane-item-label{color:var(--omh-text-readable);text-decoration:line-through;text-decoration-color:color-mix(in srgb,var(--omh-text-readable) 55%,transparent)}
.omh-pane-item[data-state=skipped] .omh-pane-item-label{color:var(--omh-text-readable)}
.omh-pane-item-note{display:block;width:fit-content;max-width:100%;box-sizing:border-box;margin:2px 0 1px;padding:0 6px;border-radius:var(--omh-r-ctl);font-size:10.5px;line-height:17px;color:var(--omh-text-readable);background:color-mix(in srgb,var(--ui-text-primary) 6%,transparent);overflow-wrap:anywhere}
.omh-pane-item-note.omh-pane-warn{background:color-mix(in srgb,var(--omh-warn) 13%,transparent)}
.omh-pane-fold{margin:2px 0;padding:2px 0 2px 24px;font-size:11px;color:var(--omh-text-readable)}
.omh-pane-catch{display:grid;grid-template-columns:22px minmax(0,1fr);gap:0 8px;align-items:center;margin:4px 0;padding:6px 8px;border-radius:var(--omh-r-card);font-size:12px;line-height:1.4;color:var(--ui-text-primary);background:color-mix(in srgb,var(--ui-text-primary) 4%,transparent);border:1px solid var(--ui-stroke-tertiary)}
.omh-pane-catch[data-tone=warn]{background:color-mix(in srgb,var(--omh-warn) 6%,transparent);border-color:color-mix(in srgb,var(--omh-warn) 24%,transparent)}
.omh-pane-catch-icon{display:grid;place-items:center;width:22px;height:22px;border-radius:var(--omh-r-row);font-size:12px;line-height:1;background:color-mix(in srgb,var(--omh-run) 14%,transparent)}
.omh-pane-catch[data-tone=warn] .omh-pane-catch-icon{background:color-mix(in srgb,var(--omh-warn) 18%,transparent)}
.omh-pane-catch-text{min-width:0;overflow-wrap:anywhere}
.omh-pane-catch-text::first-letter{text-transform:uppercase}
.omh-pane-pick{position:relative;display:inline-flex;align-items:center;min-width:0;max-width:100%;margin-left:auto;color:var(--omh-text-readable)}
.omh-pane-dag-pick{position:relative;max-width:100%;margin:0;padding:2px 20px 2px 8px;font:inherit;font-size:11px;text-align:left;color:inherit;background:transparent;border:1px solid var(--omh-edge);border-radius:var(--radius-md,6px);cursor:pointer;text-overflow:ellipsis;overflow:hidden;white-space:nowrap}\n.omh-pane-dag-pick::after{content:'';position:absolute;right:7px;top:50%;width:4px;height:4px;margin-top:-4px;border:solid currentColor;border-width:0 1.2px 1.2px 0;transform:rotate(45deg)}\n.omh-pane-dag-pick:hover,.omh-pane-dag-pick:focus-visible,.omh-pane-dag-pick[aria-expanded=true]{color:var(--ui-text-primary);background:color-mix(in srgb,var(--ui-bg-card) 70%,transparent);outline:none}\n.omh-pane-pick{position:relative;display:inline-block}
.omh-pane-pick-menu{position:absolute;z-index:50;right:0;top:100%;margin-top:4px;display:flex;flex-direction:column;min-width:100%;width:max-content;max-width:min(340px,calc(100cqw - 24px));max-height:240px;overflow-y:auto;padding:3px;background:var(--ui-bg-elevated,var(--background));border:1px solid var(--omh-edge);border-radius:var(--radius-md,6px);color:var(--ui-text-primary)}\n.omh-pane-pick-opt{display:block;width:100%;margin:0;padding:4px 8px;font:inherit;font-size:11px;text-align:left;color:var(--ui-text-secondary);background:none;border:0;border-radius:var(--radius-sm,4px);cursor:pointer;white-space:normal;overflow-wrap:anywhere}\n.omh-pane-pick-opt:hover,.omh-pane-pick-opt:focus-visible{color:var(--ui-text-primary);background:color-mix(in srgb,var(--ui-text-primary) 8%,transparent);outline:none}\n.omh-pane-pick-opt[data-on=true]{color:var(--ui-text-primary);background:var(--omh-row-active)}
.omh-pane-run{padding:0 0 3px;color:var(--ui-text-secondary);overflow-wrap:anywhere}
.omh-pane-more{padding:2px 0 0 20px;font-size:11px;color:var(--omh-text-readable)}
.omh-pane-dv-more{align-self:center;font-size:11px;color:var(--omh-text-readable)}
.omh-agent{display:grid;grid-template-columns:14px minmax(0,1fr) auto;gap:2px 6px;align-items:baseline;min-width:0;margin:0 -6px;padding:4px 6px;border-radius:var(--omh-r-row);transition:background-color .15s}
.omh-agent:hover{background:var(--omh-row-hover)}
.omh-agent-glyph{text-align:center}
.omh-agent-title{min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:var(--ui-text-primary)}
.omh-pane-mark{display:inline-block;flex:none;width:12px;height:12px;margin-right:5px;vertical-align:-2px;color:var(--omh-text-readable)}
.omh-pane-dv-card{position:relative}
.omh-pane-dv-card .omh-pane-mark{position:absolute;top:9px;right:9px;margin:0}
.omh-pane-dv-card[data-marked=true] .omh-pane-dv-title{padding-right:16px}
.omh-agent-id{font-size:11px;color:var(--omh-text-readable);white-space:nowrap}
.omh-agent-sub{grid-column:2/-1;display:grid;grid-template-columns:minmax(0,1fr) auto 52px;gap:0 6px;align-items:baseline;min-width:0;font-size:11px;color:var(--omh-text-readable)}
.omh-agent-route{min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.omh-agent-state{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.omh-agent-figure{white-space:nowrap;text-align:right}
.omh-agent[data-native] .omh-agent-sub{grid-template-columns:minmax(0,1fr) auto auto}
.omh-agent[data-native] .omh-agent-route{white-space:normal;overflow-wrap:anywhere}
.omh-agent-chat{grid-column:2/-1;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:11px;color:var(--omh-text-readable)}
.omh-pane-dv-outside{margin-top:8px}
.omh-pane-tip.tooltip-bubble{max-width:min(18rem,calc(100vw - 1.5rem));padding:8px 10px;border:1px solid var(--omh-edge);border-radius:8px;background:var(--ui-bg-elevated,var(--background));color:var(--ui-text-primary);font-size:11px;font-weight:400;line-height:1.45;box-shadow:0 8px 24px color-mix(in srgb,var(--background) 70%,transparent)}
.omh-pane-tip.tooltip-bubble [data-slot=tooltip-arrow]{fill:var(--ui-bg-elevated,var(--background))}
.omh-pane-tip-card{display:flex;flex-direction:column;gap:6px;min-width:13rem}
.omh-pane-tip-head{display:flex;align-items:baseline;gap:6px;font-weight:600}
.omh-pane-tip-mark{flex:none;font-size:10px}
.omh-pane-tip-title{min-width:0;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.omh-pane-tip-aside{margin-left:auto;padding-left:8px;font-weight:400;color:var(--ui-text-secondary);white-space:nowrap}
.omh-pane-tip-meta{margin-top:-3px;font-size:10px;color:var(--omh-text-readable)}
.omh-pane-tip-rows{display:grid;grid-template-columns:auto 1fr;column-gap:12px;row-gap:2px}
.omh-pane-tip-k{color:var(--omh-label)}
.omh-pane-tip-v{text-align:right;white-space:nowrap}
.omh-pane-tip-sub{display:block;font-size:10px;color:var(--omh-text-readable);white-space:normal}
.omh-pane-tip-text{max-width:16rem;color:var(--ui-text-secondary);white-space:pre-line}
.omh-pane-tip-note{padding-top:6px;border-top:1px solid color-mix(in srgb,var(--omh-edge) 70%,transparent);font-size:10px;line-height:1.45;color:var(--omh-text-readable)}
.omh-pane-tip-line{color:var(--ui-text-secondary)}
.omh-pane-tip-label{display:flex;justify-content:space-between;gap:8px;font-size:10px;color:var(--omh-text-readable)}
.omh-pane-tip-after{font-size:10px;color:var(--omh-text-readable);overflow-wrap:anywhere}
.omh-pane-tip-summary{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;color:var(--ui-text-secondary);overflow-wrap:anywhere}
.omh-pane-tip-rows + .omh-pane-tip-stack{padding-top:6px;border-top:1px solid color-mix(in srgb,var(--omh-edge) 70%,transparent)}
.omh-pane-tip-stack .omh-pane-dv-stack{height:6px;margin:0;border-radius:2px}
.omh-pane-tip-stack .omh-pane-dv-legend{flex:none;font-size:10px}
.omh-pane-dv-runhead,.omh-pane-tok[data-size=big]{margin:2px 0 4px;padding:8px 10px;border:1px solid var(--omh-box-edge);border-radius:var(--omh-r-card);background:var(--omh-box-fill)}
.omh-pane-dv-runhead .omh-pane-run{padding:0 0 5px;font-size:13px;font-weight:600;color:var(--ui-text-primary)}
.omh-pane-tok{min-width:0;cursor:default}
.omh-pane-tok-top{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px}
.omh-pane-tok-v{font-size:17px;font-weight:650;line-height:1.15;color:var(--ui-text-primary)}
.omh-pane-tok[data-size=big] .omh-pane-tok-v{font-size:24px}
.omh-pane-tok-u{margin-left:-6px;font-size:11px;color:var(--omh-text-readable)}
.omh-pane-tok-aside{display:inline-flex;gap:10px;margin-left:auto}
.omh-pane-tok .omh-pane-dv-stack{height:5px;margin:7px 0 0;border-radius:2px}
.omh-pane-tok[data-size=big] .omh-pane-dv-stack{height:7px}
.omh-pane-tok-split{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr) auto;gap:3px 10px;margin-top:7px;font-size:11px}
.omh-pane-tok-k{display:inline-flex;align-items:center;gap:5px;min-width:0;overflow:hidden;white-space:nowrap;color:var(--ui-text-secondary)}
.omh-pane-tok-n{text-align:right;color:var(--ui-text-primary)}
.omh-pane-tok-rule{grid-column:1/-1;margin:3px 0 1px;border-top:1px solid color-mix(in srgb,var(--omh-edge) 45%,transparent)}
.omh-pane-tok-pace{align-self:baseline}
.omh-pane-tok-k.omh-pane-tok-pace{padding-left:12px}
.omh-pane-tok-n.omh-pane-tok-pace{font-size:13px;font-weight:600}
.omh-pane-fig{display:inline-flex;align-items:baseline;gap:4px;white-space:nowrap}
.omh-pane-fig-v{font-size:13px;font-weight:600;color:var(--ui-text-primary)}
.omh-pane-fig-l{font-size:11px;color:var(--omh-text-readable)}
.omh-pane-chip-tip{display:inline-flex}
.omh-pane-tip-list,.omh-pane-tip-layers{display:flex;flex-direction:column;gap:3px;padding-top:6px;border-top:1px solid color-mix(in srgb,var(--omh-edge) 70%,transparent)}
.omh-pane-tip-li{display:grid;grid-template-columns:12px minmax(0,1fr) auto;column-gap:6px;align-items:baseline}
.omh-pane-tip-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ui-text-secondary)}
.omh-pane-tip-more{color:var(--omh-text-readable)}
.omh-pane-tip-stack{display:flex;flex-direction:column;gap:6px}
.omh-pane-tip-legend{display:flex;align-items:center;gap:8px;font-size:10px;color:var(--omh-text-readable)}
.omh-pane-tip-key{display:inline-flex;align-items:center;gap:3px}
.omh-pane-tip-swatch{width:8px;height:8px;border-radius:2px;background:currentColor}
.omh-pane-tip-layer{display:grid;grid-template-columns:22px minmax(0,1fr) auto;column-gap:6px;align-items:center;font-size:10px}
.omh-pane-tip-track{position:relative;display:block;height:5px;border-radius:3px;background:color-mix(in srgb,var(--ui-text-primary) 8%,transparent)}
.omh-pane-tip-bar{position:absolute;top:0;bottom:0;min-width:2px;border-radius:2px;background:var(--ui-text-secondary)}
.omh-pane-dv-tl-strip{position:relative;flex:1 1 auto;min-width:48px;height:6px;align-self:center;overflow:hidden;border-radius:3px;background:color-mix(in srgb,var(--ui-text-primary) 8%,transparent)}
.omh-pane-dv-tl-seg{position:absolute;top:0;bottom:0;min-width:1px;background:currentColor}
.omh-pane-dv-tl-idle{background:none}
.omh-pane-dv-tl-label{font-size:10px;color:var(--ui-text-secondary);white-space:nowrap;overflow:hidden}
.omh-pane-dv-tl-track{position:relative;height:5px;background:linear-gradient(to right,color-mix(in srgb,var(--ui-text-primary) 9%,transparent) 1px,transparent 1px) 0 0/25% 100%}
.omh-pane-dv-tl-bar{position:absolute;top:0;bottom:0;min-width:2px;border-radius:2px;background:currentColor}
.omh-pane-dv-tl-bar[data-open=true]{background:linear-gradient(to right,currentColor 70%,color-mix(in srgb,currentColor 35%,transparent))}
.omh-pane-dv-tl-wait{position:absolute;top:50%;height:0;border-top:1px dashed var(--omh-warn)}
.omh-pane-dv-tl-fig{font-size:10px;text-align:right;color:var(--ui-text-secondary);white-space:nowrap}
.omh-pane-dv-tl-body{display:flex;flex-direction:column;margin:2px 0 0 4px;padding:0 0 4px 10px;border-left:1px solid color-mix(in srgb,var(--omh-edge) 55%,transparent)}
.omh-pane-dv-tl-group{display:flex;flex-direction:column;gap:1px;padding:3px 0;border-top:1px solid var(--omh-edge)}
.omh-pane-dv-tl-group:first-child{border-top:0;padding-top:0}
.omh-pane-dv-tl-lane{display:grid;grid-template-columns:22px 12px 7em minmax(0,1fr) 40px;column-gap:5px;align-items:center;width:100%;margin:0;padding:1px 0;border:0;border-radius:var(--omh-r-ctl);background:none;font:inherit;font-size:11px;color:var(--ui-text-secondary);text-align:left;cursor:pointer}
.omh-pane-dv-tl-lane:hover,.omh-pane-dv-tl-lane:focus-visible{background:var(--ui-row-hover-background)}
.omh-pane-dv-tl-lane[aria-pressed=true]{background:var(--ui-row-active-background);color:var(--ui-text-primary)}
.omh-pane-dv-tl-lane .omh-pane-dv-tl-track{height:6px}
.omh-pane-dv-tl-glyph{font-size:10px;text-align:center}
.omh-pane-dv-tl-name{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.omh-pane-dv-tl-axis{display:grid;grid-template-columns:22px 12px 7em minmax(0,1fr) 40px;column-gap:5px;padding-top:3px;font-size:10px;color:var(--omh-text-readable)}
.omh-pane-dv-tl-ticks{grid-column:4;display:flex;justify-content:space-between}
.omh-pane-dv-orow{width:calc(100% + 12px);border:0;background:none;font:inherit;color:inherit;text-align:left;cursor:pointer}
.omh-pane-dv-orow:hover{background:var(--ui-row-hover-background)}
.omh-pane-dv-orow[aria-pressed=true]{background:var(--ui-row-active-background)}
.omh-pane-notice{margin:6px 12px 8px;border-radius:var(--omh-r-row);background:var(--chrome-action-hover);padding:6px 8px;font-size:11px;color:var(--omh-text-readable);overflow-wrap:anywhere}
.omh-pane-skeleton{height:10px;margin:6px 12px}
.omh-pane-dv{min-width:0}
@container (min-width:520px){.omh-pane-dv-facts{grid-template-columns:repeat(5,minmax(0,1fr))}}
.omh-pane-dv-canvas{position:relative;padding:4px 30px 4px 0}
.omh-pane-dv-edges{position:absolute;left:0;top:0;z-index:0;overflow:visible;pointer-events:none}
.omh-pane-dv-row{position:relative;z-index:1;display:flex;flex-wrap:wrap;justify-content:center;gap:44px 12px;margin-bottom:44px}
.omh-pane-dv-row:last-child{margin-bottom:0}
.omh-pane-dv-card{--dv-c:var(--omh-mark);box-sizing:border-box;flex:1 1 0;min-width:118px;max-width:300px;display:flex;flex-direction:column;gap:2px;margin:0;padding:7px 9px 8px;text-align:left;background:var(--ui-bg-card);border:1px solid var(--dv-c);border-radius:var(--omh-r-node);color:inherit;font:inherit;cursor:pointer;overflow:hidden;transition:opacity .15s,border-color .15s,background-color .15s}
.omh-pane-dv-card:hover{background:color-mix(in srgb,var(--ui-bg-card),var(--ui-text-primary) 6%)}
.omh-pane-dv-card:focus-visible{outline:2px solid var(--omh-brand);outline-offset:1px}
.omh-pane-dv-card[data-state=running],.omh-pane-dv-card[data-state=dispatched]{position:relative;border:1.5px solid transparent}
.omh-pane-dv-card[data-state=running]::before,.omh-pane-dv-card[data-state=dispatched]::before{content:'';position:absolute;inset:0;border-radius:inherit;padding:1.5px;background:linear-gradient(90deg,color-mix(in srgb,var(--dv-c) 15%,var(--ui-bg-card)),var(--dv-c),color-mix(in srgb,var(--dv-c) 15%,var(--ui-bg-card)));background-size:300% 100%;animation:omh-dv-flow 2.4s ease-in-out infinite alternate;-webkit-mask:linear-gradient(rgb(0,0,0),rgb(0,0,0)) content-box,linear-gradient(rgb(0,0,0),rgb(0,0,0));-webkit-mask-composite:xor;mask:linear-gradient(rgb(0,0,0),rgb(0,0,0)) content-box,linear-gradient(rgb(0,0,0),rgb(0,0,0));mask-composite:exclude;pointer-events:none}
@keyframes omh-dv-flow{from{background-position:0% 0}to{background-position:100% 0}}
@media (prefers-reduced-motion:reduce){.omh-pane-dv-card[data-state=running]::before,.omh-pane-dv-card[data-state=dispatched]::before{animation:none;background-position:50% 0}.omh-pane .omh-agent{transition:none}}
.omh-pane-dv-card[data-tone=accent]{--dv-c:var(--omh-run)}\n.omh-pane-dv-card[data-tone=ok]{--dv-c:var(--omh-ok)}
.omh-pane-dv-card[data-tone=warn]{--dv-c:var(--omh-warn)}
.omh-pane-dv-card[data-tone=error]{--dv-c:var(--omh-bad)}
.omh-pane-dv-picked{border-color:var(--omh-pick);outline:1px solid var(--omh-pick)}
.omh-pane-dv-dim{opacity:.32}
.omh-pane-dv-title{font-size:12px;font-weight:600;line-height:1.3;color:var(--ui-text-primary);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.omh-pane-dv-line{font-family:${MONO};font-size:10.5px;line-height:1.35;color:var(--omh-text-readable);overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.omh-pane-dv-wrap{white-space:normal;overflow:visible;overflow-wrap:anywhere;text-overflow:clip}
.omh-pane-dv-cr{--dv-k:var(--omh-brand)}
.omh-pane-dv-in{--dv-k:var(--omh-label)}
.omh-pane-dv-cw{--dv-k:var(--omh-lilac)}
.omh-pane-dv-out{--dv-k:var(--omh-text-readable)}
.omh-pane-dv-stack{display:flex;height:3px;margin-top:4px;border-radius:1px;background:var(--ui-stroke-tertiary);overflow:hidden}
.omh-pane-dv-big{height:6px;margin:6px 0 8px;border-radius:2px}
.omh-pane-dv-stack i{display:block;height:100%;min-width:0;background:var(--dv-k)}
.omh-pane-dv-ring{display:block}
.omh-pane-dv-track{fill:none;stroke:var(--ui-stroke-tertiary)}
.omh-pane-dv-arc{fill:none;stroke:var(--dv-k)}
.omh-pane-dv-edge,.omh-pane-dv-tip{--dv-e:var(--omh-mark);stroke:var(--dv-e);stroke-width:1.2}
.omh-pane-dv-edge{fill:none}
.omh-pane-dv-tip{fill:var(--dv-e);stroke-width:1}
.omh-pane-dv-edge[data-tone=done],.omh-pane-dv-tip[data-tone=done]{--dv-e:var(--omh-text-readable)}
.omh-pane-dv-edge[data-tone=accent],.omh-pane-dv-tip[data-tone=accent]{--dv-e:var(--omh-run)}
.omh-pane-dv-edge[data-tone=error],.omh-pane-dv-tip[data-tone=error]{--dv-e:var(--omh-bad)}
.omh-pane-dv-edge[data-hot=true],.omh-pane-dv-tip[data-hot=true]{--dv-e:var(--omh-pick)}
.omh-pane-dv-edge[data-hot=true]{stroke-width:1.6}
.omh-pane-dv-edge[data-hollow=true]{stroke-dasharray:4 3}
.omh-pane-dv-edge[data-origin=true]{stroke-dasharray:2 3;opacity:.55}
.omh-pane-dv-tip[data-origin=true]{opacity:.55}
.omh-pane-dv-edge[data-elided=true]{stroke-dasharray:1 3;opacity:.55}
.omh-pane-dv-tip[data-elided=true]{opacity:.55}
.omh-pane-dv-edgebar{display:flex;justify-content:flex-end;padding:0 0 4px}
.omh-pane-dv-tip[data-hollow=true]{fill:var(--background)}
.omh-pane-dv-edge[data-dim=true],.omh-pane-dv-tip[data-dim=true]{opacity:.3}
.omh-pane-dv-detail{margin-top:12px;padding:10px;min-width:0;background:var(--ui-bg-card);border:1px solid var(--omh-edge);border-radius:var(--radius-md,4px)}
.omh-pane-dv-head{display:flex;align-items:flex-start;gap:8px}
.omh-pane-dv-badge{display:inline-flex;align-items:center;gap:5px;margin-top:2px;font-family:${MONO};font-size:11px;font-weight:600;white-space:nowrap}
.omh-pane-dv-name{min-width:0;font-size:13px;font-weight:700;line-height:1.35;overflow-wrap:anywhere}
.omh-pane-dv-x{box-sizing:border-box;flex:none;margin:0 0 0 auto;padding:1px 6px;font:inherit;font-size:11px;color:var(--omh-text-readable);background:none;border:1px solid var(--ui-stroke-tertiary);border-radius:3px;cursor:pointer}
.omh-pane-dv-x:hover{color:var(--ui-text-primary);background:var(--chrome-action-hover)}
.omh-pane-dv-chips{display:flex;flex-wrap:wrap;gap:4px;margin:8px 0}
.omh-pane-dv-chip{box-sizing:border-box;display:inline-flex;align-items:center;max-width:100%;height:19px;margin:0;padding:0 7px;font-family:${MONO};font-size:10.5px;color:var(--ui-text-secondary);background:none;border:1px solid var(--ui-stroke-tertiary);border-radius:3px;white-space:nowrap}
.omh-pane-dv-chip-t{display:block;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.omh-pane-dv-chip-model{color:var(--ui-text-primary);border-color:var(--omh-edge)}
.omh-pane-dv-chip-warn{color:var(--omh-warn);border-color:var(--omh-warn)}
.omh-pane-dv-link{position:relative;cursor:pointer}
.omh-pane-dv-link:hover{color:var(--ui-text-primary);border-color:var(--omh-edge)}
.omh-pane-dv-text{margin:0 0 8px;color:var(--ui-text-secondary);overflow-wrap:anywhere}
.omh-pane-dv-facts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 10px;margin:10px 0}
.omh-pane-dv-fact{display:flex;flex-direction:column;min-width:0}
.omh-pane-dv-fact-l{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--omh-text-readable)}
.omh-pane-dv-fact-v{font-family:${MONO};font-size:12px;color:var(--ui-text-primary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.omh-pane-dv-usage{display:flex;align-items:center;gap:12px;padding:8px 0;border-top:1px solid var(--omh-edge)}
.omh-pane-dv-usage-ring{display:flex;flex:none}
.omh-pane-dv-legend{flex:1;min-width:0;display:grid;grid-template-columns:minmax(0,1fr) auto auto;gap:2px 8px;align-items:baseline;font-family:${MONO};font-size:11px}
.omh-pane-dv-legend-k{display:inline-flex;align-items:center;gap:5px;min-width:0;color:var(--ui-text-secondary);white-space:nowrap}
.omh-pane-dv-swatch{display:inline-block;flex:none;width:7px;height:7px;border-radius:1px;background:var(--dv-k)}
.omh-pane-dv-legend-n{text-align:right;color:var(--ui-text-primary)}
.omh-pane-dv-legend-p{min-width:38px;text-align:right;color:var(--omh-text-readable)}
.omh-pane-dv-sec{margin-top:8px;padding-top:8px;border-top:1px solid var(--omh-edge)}
.omh-pane-dv-sec-l{display:block;margin-bottom:4px;font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--omh-text-readable)}
.omh-pane-dv-links{display:flex;flex-wrap:wrap;gap:4px}
.omh-pane-dv-stats{margin:8px 0 0}
.omh-pane-dv-stats-h{display:flex;align-items:center;gap:6px;min-height:22px;padding:0;list-style:none;cursor:pointer;font-size:11.5px;font-weight:600;color:var(--ui-text-secondary)}
.omh-pane-dv-stats-h::-webkit-details-marker{display:none}
.omh-pane-dv-stats-h::before{content:'▸';flex:none;width:10px;font-size:9px;color:var(--omh-text-readable)}
.omh-pane-dv-stats[open] .omh-pane-dv-stats-h::before{content:'▾'}
.omh-pane-dv-stats-c{margin-left:auto;font-size:11px;font-weight:400;text-transform:none;letter-spacing:0;color:var(--omh-text-readable)}
.omh-pane-dv-stats-body{margin:2px 0 0 4px;padding:0 0 4px 10px;border-left:1px solid color-mix(in srgb,var(--omh-edge) 55%,transparent)}
.omh-pane-dv-sub{cursor:default}
.omh-pane-dv-sub::before{content:''}
.omh-pane-dv-graph{margin-top:8px}
.omh-pane-dv-graph-body,.omh-pane-dv-outside-body{margin:2px 0 0 4px;padding:0 0 4px 10px;border-left:1px solid color-mix(in srgb,var(--omh-edge) 55%,transparent)}
.omh-pane-dv-sub .omh-pane-seg.omh-pane-dv-modes{margin:0 0 0 auto}
.omh-pane-dv-sub .omh-pane-dv-modes .omh-pane-seg-b{padding:1px 7px;font-size:10.5px;font-weight:400}
.omh-pane-dv-mrow + .omh-pane-dv-path{margin-top:8px;padding-top:6px;border-top:1px dashed color-mix(in srgb,var(--omh-edge) 55%,transparent)}
.omh-pane-dv-mrow{box-sizing:border-box;display:grid;grid-template-columns:minmax(0,1.5fr) 28px 54px minmax(60px,1fr) 56px;gap:0 8px;align-items:center;width:100%;margin:0;padding:4px 0;font-family:${MONO};font-size:11px;text-align:left;color:inherit;background:none;border:0;border-top:1px solid var(--ui-stroke-tertiary);transition:background-color .15s}
button.omh-pane-dv-mrow{cursor:pointer}
button.omh-pane-dv-mrow:hover{background:var(--chrome-action-hover)}
.omh-pane-dv-mrow[data-on=true]{background:color-mix(in srgb,var(--omh-pick) 10%,transparent)}
.omh-pane-dv-mh{padding:0 0 3px;font-family:inherit;font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--omh-text-readable);border-top:0}
.omh-pane-dv-cell{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.omh-pane-dv-num{text-align:right}
.omh-pane-dv-mini{display:flex;align-items:center;gap:5px;min-width:0}
.omh-pane-dv-bar{flex:1;height:4px;border-radius:2px;background:var(--ui-stroke-tertiary);overflow:hidden}
.omh-pane-dv-bar i{display:block;height:100%;background:var(--omh-brand)}
.omh-pane-dv-mini-n{min-width:32px;text-align:right}
.omh-pane-dv-path{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin-top:6px}
.omh-pane-dv-path-l{margin-right:4px;font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--omh-text-readable)}
.omh-pane-dv-arrow{font-family:${MONO};color:var(--omh-text-readable)}
.omh-pane-dv-hl{margin:0 0 0 auto;padding:0;font:inherit;font-size:11px;color:var(--omh-run);background:none;border:0;cursor:pointer}
@media (pointer:coarse),(max-width:640px){.omh-pane-dv-x,.omh-pane-dv-link,.omh-pane-dv-hl{position:relative;height:32px;padding:0 12px;-webkit-tap-highlight-color:transparent}.omh-pane-dv-hl{padding:0 6px}.omh-pane-dv-x::after,.omh-pane-dv-link::after,.omh-pane-dv-hl::after{content:'';position:absolute;inset:-7px -5px}.omh-pane-dv-chips,.omh-pane-dv-links,.omh-pane-dv-path{gap:14px 8px}.omh-pane-dv-path{margin-top:14px}.omh-pane-dv-stats-h{padding:16px 0}.omh-pane-dv-sub{padding:4px 0}.omh-pane-dv-mrow{padding:16px 0}.omh-pane-dv-mh{padding:0 0 3px}.omh-pane-dv-card{padding:9px 10px 10px;-webkit-user-select:none;user-select:none;-webkit-tap-highlight-color:transparent}}
.omh-pane-seg{display:inline-flex;margin-left:8px;border:1px solid var(--omh-edge);border-radius:var(--radius-md,6px);overflow:hidden}
.omh-pane-seg-b{margin:0;padding:1px 8px;font:inherit;font-size:10.5px;text-transform:none;letter-spacing:0;color:var(--omh-text-readable);background:none;border:0;cursor:pointer}
.omh-pane-seg-b[aria-pressed=true]{color:var(--ui-text-primary);background:var(--ui-control-active-background,color-mix(in srgb,var(--ui-text-primary) 10%,transparent))}
.omh-pane-ub-c0{--dv-k:var(--omh-brand)}
.omh-pane-ub-c1{--dv-k:var(--omh-lilac)}
.omh-pane-ub-c2{--dv-k:var(--omh-label)}
.omh-pane-ub-c3{--dv-k:var(--omh-warn)}
.omh-pane-ub-c4{--dv-k:var(--omh-run)}
.omh-pane-ub-c5{--dv-k:var(--omh-lime)}
.omh-pane-ub-c6{--dv-k:color-mix(in srgb,var(--ui-blue) 45%,var(--ui-text-primary))}
.omh-pane-ub-c7{--dv-k:var(--omh-text-readable)}
.omh-pane-ub-legend{margin-top:2px}
.omh-bar{display:inline-flex;height:100%;align-items:center;gap:4px;border-radius:0;padding:0 6px;font-size:.6875rem;color:var(--ui-text-tertiary);font-variant-numeric:tabular-nums;white-space:nowrap;transition:background-color .15s,color .15s}
.omh-bar:hover{background:var(--chrome-action-hover);color:var(--ui-text-primary)}
.omh-bar-brand{font-weight:700;color:var(--omh-brand)}
.omh-bar-seg+.omh-bar-seg::before{content:'·';margin:0 3px;color:var(--ui-text-quaternary)}
.omh-pane-section-toggle{display:flex;align-items:baseline;gap:8px;flex:1;min-width:0;margin:0;padding:0;font:inherit;color:inherit;text-align:left;background:none;border:0}
button.omh-pane-section-toggle{cursor:pointer}
button.omh-pane-section-toggle:focus-visible{outline:2px solid var(--omh-brand);outline-offset:2px;border-radius:2px}
.omh-pane-section-fold{flex:none;width:9px;font-size:9px;color:var(--ui-text-tertiary)}
.omh-pane-sec[data-open=false]{padding-bottom:2px}
.omh-pane-controls{display:inline-flex;align-items:center;gap:6px;flex:none;min-width:0;max-width:62%}
.omh-pane-controls .omh-pane-pick{margin-left:0}
.omh-pane-controls .omh-pane-pick~.omh-pane-pick{flex:none}
.omh-pane-empty{display:flex;flex-direction:column;gap:1px;margin:2px 0;padding:7px 10px;border-radius:var(--omh-r-card);font-size:11.5px;color:var(--omh-text-readable);background:color-mix(in srgb,var(--ui-text-primary) 3%,transparent)}
.omh-pane-empty-title{color:var(--ui-text-secondary)}
.omh-pane-empty-quiet .omh-pane-empty-title{color:var(--omh-text-readable)}
.omh-pane-menu-label{display:block;padding:6px 8px 2px;font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--omh-text-readable)}
.omh-pane-opt-mark{display:inline-block;width:14px;color:var(--omh-pick)}
.omh-pane-seg-b:disabled{opacity:.45;cursor:default}
.omh-pane-seg.omh-pane-dv-modes{display:flex;width:max-content;max-width:100%;margin:10px 0 4px}
.omh-pane-dv-modes .omh-pane-seg-b{padding:2px 9px;font-size:11px}
.omh-pane-dv-modes .omh-pane-seg-b+.omh-pane-seg-b{border-left:1px solid var(--omh-edge)}
.omh-pane-dv-tagged{padding-top:20px}
.omh-pane-dv-layer-tag{position:absolute;left:0;top:-19px;z-index:2;margin:0;padding:0 4px;font-family:${MONO};font-size:10px;line-height:16px;color:var(--omh-text-readable);background:color-mix(in srgb,var(--background) 85%,transparent);border:0;border-radius:3px;cursor:pointer}
.omh-pane-dv-layer-tag:hover,.omh-pane-dv-layer-tag:focus-visible{color:var(--ui-text-primary);background:var(--chrome-action-hover);outline:none}
.omh-pane-dv-card.omh-pane-dv-layer{flex:1 1 100%;max-width:none;flex-direction:row;flex-wrap:wrap;align-items:center;gap:2px 10px;padding:6px 9px;border-style:dashed}
.omh-pane-dv-layer-name{font-family:${MONO};font-size:11px;color:var(--ui-text-secondary);white-space:nowrap}
.omh-pane-dv-tallies{display:flex;flex-wrap:wrap;gap:2px 8px;margin-left:auto;font-family:${MONO};font-size:10.5px}
.omh-pane-dv-tally{white-space:nowrap}
@container (max-width:300px){.omh-pane-section{flex-wrap:wrap}.omh-pane-section-toggle{flex-basis:14em}.omh-pane-controls{max-width:100%;margin-left:auto}.omh-pane-dv-card{min-width:100px}.omh-pane-dv-canvas{padding-right:22px}.omh-pane-dv-row{gap:44px 10px}.omh-pane-dv-mrow{grid-template-columns:28px 54px minmax(60px,1fr) 56px;row-gap:1px}.omh-pane-dv-mrow .omh-pane-dv-cell:first-child{grid-column:1/-1}.omh-pane-tok-split{grid-template-columns:minmax(0,1fr) auto}}
/* The DAG page: the pane's root with a page's layout. A list column of rows, then the picked run; the node detail sits
   beside the graph where the run's column is wide and under it where it is not. Its sizes are roles too. */
.omh-pane-page{--omh-pg-pad:16px;--omh-pg-top:12px;--omh-pg-list:280px;--omh-pg-title-font:inherit;--omh-pg-title-size:15px;--omh-pg-title-weight:600}
.omh-pane-layout{display:grid;grid-template-areas:'head main' 'list main';grid-template-columns:var(--omh-pg-list) minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);min-height:0;flex:1}
.omh-pane-page-head{grid-area:head;display:flex;align-items:baseline;flex-wrap:wrap;gap:8px 12px;min-width:0;padding:24px 18px 15px;border-right:1px solid var(--omh-edge)}
.omh-pane-page-title{margin:0;font-family:var(--omh-pg-title-font);font-size:var(--omh-pg-title-size);font-weight:var(--omh-pg-title-weight);line-height:1.2;color:var(--ui-text-primary)}
.omh-pane-page-sub{margin-left:auto;font-size:11px;color:var(--omh-text-readable);white-space:nowrap}
.omh-pane-page-machines{order:3;display:flex;align-items:center;flex-wrap:wrap;gap:8px;min-width:0;max-width:100%;margin-top:8px}
.omh-pane-machine-label{display:flex;align-items:center;justify-content:space-between;gap:8px;flex:1 0 100%;font-size:12px;color:var(--omh-text-readable);min-width:0;max-width:100%}
.omh-pane-machine-label select{flex:1;max-width:100%;min-width:0;font:inherit;color:var(--ui-text-primary);background:var(--ui-bg-card);border:1px solid var(--omh-edge);border-radius:var(--omh-r-ctl);padding:6px 8px;text-overflow:ellipsis}
.omh-pane-machine-label select:focus-visible{outline:2px solid var(--ui-accent);outline-offset:2px}
.omh-pane-page-machines .omh-pane-page-act{margin:0;padding:3px 0;font-size:12px;color:var(--omh-text-readable);border:0}
.omh-pane-page-body{display:contents}
.omh-pane-page-list{grid-area:list;min-width:0;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:0 10px 24px;border-right:1px solid var(--omh-edge)}
.omh-pane-page-main{grid-area:main;min-width:0;min-height:0;overflow-y:auto;overscroll-behavior:contain;container-type:inline-size;padding:var(--omh-pg-top) max(var(--omh-pg-pad),calc((100% - 65rem)/2)) 2rem}
.omh-pane-page-cap{display:flex;align-items:baseline;gap:8px;margin:12px 0 4px;font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.08em;color:var(--omh-label)}
.omh-pane-page-cap-n{margin-left:auto;font-weight:400;letter-spacing:0;text-transform:none;color:var(--omh-text-readable)}
.omh-pane-page-list .omh-pane-page-cap{padding:0 6px}
.omh-pane-page-run{width:100%;margin:0 0 3px;padding:10px 9px;gap:5px 6px;border:0;background:none;font:inherit;color:inherit;text-align:left;cursor:pointer}
.omh-pane-page-run[aria-current=true]{background:var(--omh-row-active)}
.omh-pane-page-run:focus-visible{outline:2px solid var(--omh-pick);outline-offset:-2px}
.omh-pane-page-line{margin:0;padding:6px;font-size:11.5px;color:var(--omh-text-readable);overflow-wrap:anywhere}
.omh-pane-page-runhead{display:flex;flex-direction:column;gap:8px;min-width:0}
.omh-pane-page-runline{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;min-width:0}
.omh-pane-page-name{min-width:0;margin:0;font-size:20px;font-weight:600;line-height:1.2;color:var(--ui-text-primary);overflow-wrap:anywhere}
.omh-pane-page-state{font-family:${MONO};font-size:11px;font-weight:600;white-space:nowrap;color:var(--omh-text-readable)}
.omh-pane-page-meta{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 14px;font-size:12px;font-variant-numeric:tabular-nums;color:var(--omh-text-readable)}
.omh-pane-page-goal{margin:0;max-width:76ch;color:var(--ui-text-secondary);overflow-wrap:anywhere}
.omh-pane-page-sec{min-width:0;margin-top:14px}
.omh-pane-page-sec .omh-pane-page-cap{margin-top:0}
.omh-pane-page-verdict{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px;font-size:12px;color:var(--omh-text-readable);overflow-wrap:anywhere}
.omh-pane-page-verdict .omh-pane-page-cap{margin:0}
.omh-pane-page-verdict-w{font-family:${MONO};font-weight:600}
.omh-pane-page-crit{display:grid;grid-template-columns:14px minmax(0,max-content) minmax(0,1fr) auto;gap:0 8px;align-items:baseline;padding:8px 0;border-top:1px solid var(--omh-edge);font-size:13px}
.omh-pane-page-crit-id{font-family:var(--omh-mono);font-size:11px;color:var(--omh-text-readable);overflow-wrap:anywhere;max-width:14ch}
.omh-pane-page-crit-text{min-width:0;color:var(--ui-text-secondary);overflow-wrap:anywhere}
.omh-pane-page-crit-w{font-family:${MONO};font-size:10.5px;color:var(--omh-text-readable);white-space:nowrap}
.omh-pane-page-work{display:grid;grid-template-columns:minmax(0,1fr);gap:16px 24px;align-items:start;margin-top:16px;padding-top:16px;border-top:1px solid var(--omh-edge)}
.omh-pane-page-graph{min-width:0;padding-bottom:32px}
/* A picked node's detail stays in view while its graph scrolls: a sheet at the foot of the run's column, and a
   column of its own beside the graph where there is room for both. */
.omh-pane-page-node{position:sticky;bottom:0;z-index:3;box-sizing:border-box;min-width:0;max-height:min(46vh,420px);margin:0 calc(-1*var(--omh-pg-pad));padding:10px var(--omh-pg-pad) 16px;overflow-y:auto;overscroll-behavior:contain;border-top:1px solid var(--omh-edge);background:var(--background)}
@container (min-width:660px){.omh-pane-page-work[data-node=true]{grid-template-columns:minmax(0,1fr) clamp(252px,33%,360px)}.omh-pane-page-work[data-node=true] .omh-pane-page-node{top:0;bottom:auto;z-index:auto;max-height:calc(100vh - 190px);margin:0;padding:0 4px 12px 20px;overflow-y:auto;border-top:0;border-left:1px solid var(--omh-edge);background:none}}
/* The run route carries no usage for a node, so a card on the page has no bar to fill. */
.omh-pane-page-graph .omh-pane-dv-stack{display:none}
.omh-pane-page-facts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 12px;margin-top:10px}
.omh-pane-page-att{display:grid;grid-template-columns:auto auto minmax(0,1fr);gap:5px 8px;align-items:baseline;padding:10px 0;border-top:1px solid var(--omh-edge);font-size:12px}
.omh-pane-page-att-n{font-family:${MONO};color:var(--omh-text-readable)}
.omh-pane-page-att-state{font-family:${MONO};font-weight:600;color:var(--omh-text-readable)}
.omh-pane-page-att-when{font-family:var(--omh-mono);text-align:right;color:var(--omh-text-readable);overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.omh-pane-page-att-text{grid-column:1/-1;color:var(--ui-text-secondary);overflow-wrap:anywhere;font-size:13px;line-height:1.55}
.omh-pane-page-handoff{box-sizing:border-box;max-height:320px;margin:0;padding:8px 10px;overflow:auto;border:1px solid var(--omh-box-edge);border-radius:var(--omh-r-card);background:var(--omh-box-fill);font-family:${MONO};font-size:11px;line-height:1.5;color:var(--ui-text-secondary);white-space:pre-wrap;overflow-wrap:anywhere}
.omh-pane-page-note{margin:4px 0 0;font-size:11px;color:var(--omh-text-readable)}
.omh-pane-page-link{display:block;max-width:100%;margin:0;padding:3px 0;border:0;background:none;font-family:${MONO};font-size:11px;text-align:left;color:var(--omh-run);cursor:pointer;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
button.omh-pane-page-link:hover{text-decoration:underline}
.omh-pane-page-link-off{color:var(--omh-text-readable);cursor:text;white-space:normal;overflow-wrap:anywhere}
.omh-pane-page-act{margin:14px 0 0;padding:7px 12px;font:inherit;font-size:13px;font-weight:500;color:var(--ui-text-primary);background:none;border:1px solid var(--omh-edge);border-radius:var(--omh-r-ctl);cursor:pointer}
.omh-pane-page-act:hover{background:var(--omh-row-hover)}
.omh-pane-dag-open{flex:none;margin:0;padding:1px 5px;font:inherit;font-size:11px;line-height:1.3;color:var(--omh-text-readable);background:none;border:1px solid var(--omh-edge);border-radius:var(--omh-r-ctl);cursor:pointer}
.omh-pane-dag-open:hover,.omh-pane-dag-open:focus-visible{color:var(--ui-text-primary);background:var(--omh-row-hover);outline:none}
@container (max-width:940px){
.omh-pane-layout{grid-template-areas:'head' 'list' 'main';grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,auto) minmax(0,1fr)}
.omh-pane-page-head{padding:12px var(--omh-pg-pad);border-right:0;align-items:center}
.omh-pane-page-machines{order:0;flex:1;margin:0;flex-wrap:wrap}
.omh-pane-machine-label{flex:1 1 160px}
.omh-pane-page-list{max-height:142px;border-right:0;border-bottom:1px solid var(--omh-edge);display:flex;align-items:center;overflow:auto;gap:4px;padding:6px var(--omh-pg-pad) 10px}
.omh-pane-page-list .omh-pane-page-cap{flex:none;gap:6px;margin:0}
.omh-pane-page-list .omh-pane-page-run{flex:0 0 210px;margin:0}
.omh-pane-page-list .omh-pane-page-line{flex:none;max-width:85%}
.omh-pane-page-main{padding-top:18px}
}
@container (max-width:540px){
.omh-pane-page-head{padding:10px 14px;gap:6px}
.omh-pane-page-machines{order:3;flex:1 0 100%}
.omh-pane-page-crit{grid-template-columns:14px minmax(0,1fr) auto}
.omh-pane-page-crit-id{grid-column:2;max-width:none}
.omh-pane-page-crit-text{grid-column:2}
.omh-pane-page-crit-w{grid-column:3;grid-row:1}
.omh-pane-page-node{max-height:38vh}
}
/* A chat row's chip: OMH's item in the app's own chrome, as the status bar's is, so it takes that root's roles and
   resets what a row does not want of a bar item. */
.omh-bar-run{height:auto;gap:0;padding:0 5px;border-radius:var(--omh-r-pill);font-family:${MONO};font-size:10px;line-height:15px;color:var(--omh-run);background:color-mix(in srgb,var(--omh-run) 14%,transparent);cursor:pointer}
.omh-bar-run-bad{margin-right:5px;color:var(--omh-bad)}
.omh-bar-run:hover{color:var(--omh-run);background:color-mix(in srgb,var(--omh-run) 24%,transparent)}
.omh-pane-page-run .omh-agent-title{font-size:13px;font-weight:500;line-height:1.4}
.omh-pane-page-run .omh-agent-id{font-size:11px;color:var(--omh-text-readable)}
.omh-pane-page-run .omh-agent-sub{grid-template-columns:minmax(0,1fr) auto auto;gap:6px}
.omh-pane-page-run[aria-current=true] .omh-agent-title{font-weight:650}
.omh-pane-page-meta span:first-child{font-weight:600;color:var(--ui-text-primary)}
.omh-pane-page-runhead .omh-pane-original{flex:none;margin:0 0 0 auto}
.omh-pane-progress{height:3px;overflow:hidden;display:flex;gap:0;margin-top:7px;border-radius:2px;background:var(--omh-edge)}
.omh-pane-progress i{display:block;background:var(--omh-run)}
.omh-pane-progress [data-part=done]{background:var(--omh-ok)}
.omh-pane-progress [data-part=failed]{background:var(--omh-bad)}
.omh-pane-progress [data-part=parked]{background:var(--omh-warn)}
.omh-pane-review,.omh-pane-brief,.omh-pane-inspect{display:flex;align-items:baseline;gap:8px;min-width:0;max-width:100%;margin:0;padding:0;border:0;text-align:left;background:none;color:var(--ui-text-primary);font:inherit;line-height:1.5;overflow-wrap:anywhere}
.omh-pane-review{align-self:flex-start;font-weight:500;font-size:14px}
.omh-pane-review[data-tone=error]{color:var(--omh-bad)}
.omh-pane-inspect{padding:4px 0;color:var(--omh-run)}
.omh-pane-brief{margin:3px 12px 6px;line-height:1.45}
.omh-pane-jump{color:var(--omh-run);flex:none}
.omh-pane :is(button.omh-pane-review,button.omh-pane-brief,.omh-pane-inspect,.omh-pane-change){cursor:pointer}
.omh-pane :is(button.omh-pane-review,button.omh-pane-brief,.omh-pane-inspect,.omh-pane-change):hover{text-decoration:underline;text-underline-offset:3px}
.omh-pane-changes{display:flex;align-items:baseline;flex-wrap:wrap;gap:5px 12px;margin-top:12px;font-size:13px}
.omh-pane-changes-since,.omh-pane-changes-more,.omh-pane-summary-meta,.omh-pane-observed{font-size:12px;color:var(--omh-text-readable);font-variant-numeric:tabular-nums}
.omh-pane-change{border:0;background:none;padding:0;font:inherit;color:var(--omh-run);overflow-wrap:anywhere}
.omh-pane-observed{display:block;margin-top:8px}
.omh-pane-stale{margin:0;color:var(--omh-bad)}
.omh-pane-criteria,.omh-pane-routing{margin-top:12px;min-width:0}
.omh-pane :is(.omh-pane-criteria,.omh-pane-routing) summary{font-size:13px;cursor:pointer;line-height:1.6;font-weight:550;color:var(--ui-text-secondary)}
.omh-pane :is(.omh-pane-criteria,.omh-pane-routing) summary:hover{color:var(--ui-text-primary)}
.omh-pane-summary-meta{margin-left:10px;font-weight:400}
.omh-pane-criteria summary{padding:4px 0}
.omh-pane-page-node .omh-pane-dv-head{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:4px 10px}
.omh-pane-page-node .omh-pane-dv-name{grid-column:1/-1;grid-row:2;font-size:17px;font-weight:600;line-height:1.35}
.omh-pane-page-node .omh-pane-dv-x{grid-column:2;grid-row:1;padding:4px 8px;font-size:12px}
.omh-pane-page-node .omh-pane-page-note{font-size:12px;line-height:1.5}
.omh-pane-relations{margin-top:12px}
.omh-pane-relations .omh-pane-dv-link{min-width:0;max-width:100%;height:auto;min-height:26px;font-size:12px;line-height:1.4;text-align:left;padding:4px 7px}
@media (pointer:coarse),(max-width:640px){.omh-pane-relations .omh-pane-dv-link{min-height:32px}}
.omh-pane-relations .omh-pane-dv-chip-t{white-space:normal;overflow-wrap:anywhere}
.omh-pane-viewbar{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px}
.omh-pane-viewbar .omh-pane-dv-modes{margin:0;flex-wrap:wrap;max-width:100%}
.omh-pane-views{display:flex;align-items:stretch;gap:14px}
.omh-pane-views button{margin:0;padding:5px 1px;font:inherit;font-weight:500;font-size:12px;border:0;border-bottom:2px solid transparent;color:var(--omh-text-readable);background:none;cursor:pointer}
.omh-pane-views button:hover,.omh-pane-views button[aria-pressed=true]{color:var(--ui-text-primary)}
.omh-pane-views button[aria-pressed=true]{border-color:var(--omh-run)}
.omh-pane-step-list{display:grid;gap:2px}
.omh-pane-step{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:baseline;gap:8px;padding:8px 6px;text-align:left;border-radius:var(--omh-r-row);border:0;background:none;color:inherit;font:inherit;cursor:pointer}
.omh-pane-step:hover{background:var(--omh-row-hover)}
.omh-pane-step[aria-pressed=true]{background:var(--omh-row-active)}
.omh-pane-step-name{min-width:0;overflow-wrap:anywhere;font-weight:500}
.omh-pane-step-word{font-size:12px}
.omh-pane :is(.omh-pane-views button,.omh-pane-step,.omh-pane-review,.omh-pane-brief,.omh-pane-inspect,.omh-pane-change,.omh-pane-criteria summary,.omh-pane-routing summary):focus-visible{outline:2px solid var(--omh-run);outline-offset:1px}
.omh-pane-page-graph .omh-pane-dv-graph-body{border:0;padding:6px 0;margin:0}
.omh-pane-page-graph .omh-pane-dv-card{min-width:min(9rem,100%);max-width:15rem;padding:11px 13px;gap:5px}
.omh-pane-page-graph .omh-pane-dv-title{font-size:14px;font-weight:550}
.omh-pane-page-graph .omh-pane-dv-line{font-size:12px}
.omh-pane-page-graph .omh-pane-dv-picked{outline:2px solid var(--omh-run);outline-offset:1px}
.omh-pane-page-graph .omh-pane-dv-card:focus-visible{outline:2px solid var(--omh-run);outline-offset:3px}
.omh-pane-page-graph .omh-pane-dv-modes .omh-pane-seg-b{padding:5px 9px;font-size:12px}
.omh-pane-page-graph .omh-pane-views button{font-size:14px;min-height:32px}
@media (pointer:coarse){.omh-pane :is(.omh-pane-views button,.omh-pane-brief,.omh-pane-inspect,.omh-pane-change,.omh-pane-step,.omh-pane-page-act){min-height:40px}}
/* Tone classes last: a tone on a cell wins over the cell's own resting colour. */
.omh-pane-accent{color:var(--omh-run)}\n.omh-pane-ok{color:var(--omh-ok)}
.omh-pane-warn{color:var(--omh-warn)}
.omh-pane-error{color:var(--omh-bad)}
.omh-pane-tl-one{color:color-mix(in srgb,var(--omh-run) 40%,var(--background))}
.omh-pane-tl-few{color:color-mix(in srgb,var(--omh-run) 70%,var(--background))}
.omh-pane-tl-many{color:var(--omh-run)}
.omh-pane-muted{color:var(--omh-text-readable)}
.omh-pane-tertiary{color:var(--omh-text-readable)}
.omh-pane-secondary{color:var(--ui-text-secondary)}
.omh-pane-primary{color:var(--ui-text-primary)}
.omh-pane-mark{color:var(--omh-mark)}

/* The redesigned shell (data-shell='portal' on the root): the pane takes that shell's own roles, so it reads as one
   of its side panes: its body and mono fonts, hairlines for every rule, ink for labels and what is picked, its one
   brand blue for what runs, its status family, radius by role (chip, control, card, floating), fills where the
   classic look draws a box, and a plain edge where it animates one. Classic reads the rules above unchanged. */
:root[data-shell='portal'] :is(.omh-pane,.omh-bar,.omh-pane-tip){--omh-text-readable:var(--portal-text-tertiary);--omh-edge:var(--portal-stroke-hairline);--omh-brand:var(--portal-text-primary);--omh-pick:var(--portal-text-primary);--omh-label:var(--portal-text-quaternary);--omh-run:var(--portal-text-brand);--omh-ok:var(--portal-text-tertiary);--omh-warn:var(--portal-text-secondary);--omh-bad:var(--portal-status-error-ink);--omh-row-hover:var(--portal-surface-row-hover);--omh-row-active:var(--portal-surface-selected);--omh-mono:var(--portal-font-mono);--omh-r-pill:var(--portal-radius-chip);--omh-r-card:var(--portal-radius-card);--omh-r-row:var(--portal-radius-control);--omh-r-ctl:var(--portal-radius-control);--omh-r-node:var(--portal-radius-card);--omh-box-edge:transparent;--omh-box-fill:transparent}
:root[data-shell='portal'] .omh-pane{font-family:var(--portal-font-body)}
:root[data-shell='portal'] .omh-pane-dv-detail{padding:10px 0 0;border:0;border-top:1px solid var(--omh-edge);border-radius:0;background:none}
:root[data-shell='portal'] :is(.omh-pane-dag-pick,.omh-pane-seg,.omh-pane-pick-opt){border-radius:var(--portal-radius-control)}
:root[data-shell='portal'] .omh-pane-pick-menu{border-radius:var(--portal-radius-floating);background:var(--portal-surface-elevated)}
:root[data-shell='portal'] .omh-pane-tip.tooltip-bubble{border-radius:var(--portal-radius-floating);background:var(--portal-surface-elevated)}
:root[data-shell='portal'] .omh-pane-tip.tooltip-bubble [data-slot=tooltip-arrow]{fill:var(--portal-surface-elevated)}
:root[data-shell='portal'] :is(.omh-pane-dv-card[data-state=running],.omh-pane-dv-card[data-state=dispatched]){border:1px solid var(--dv-c)}
:root[data-shell='portal'] :is(.omh-pane-dv-card[data-state=running],.omh-pane-dv-card[data-state=dispatched])::before{content:none}
:root[data-shell='portal'] :is(.omh-pane-dv-card,button.omh-pane-section-toggle):focus-visible{outline:var(--portal-focus-ring-width) solid var(--portal-focus-ring-color);outline-offset:var(--portal-focus-ring-offset)}
:root[data-shell='portal'] :is(.omh-pane-ub-c0,.omh-pane-dv-cr){--dv-k:color-mix(in srgb,var(--portal-text-primary) 62%,transparent)}
:root[data-shell='portal'] .omh-pane-dv-cw{--dv-k:color-mix(in srgb,var(--portal-text-primary) 38%,transparent)}
:root[data-shell='portal'] .omh-pane-dv-in{--dv-k:color-mix(in srgb,var(--portal-text-primary) 22%,transparent)}
:root[data-shell='portal'] .omh-pane-dv-out{--dv-k:color-mix(in srgb,var(--portal-text-primary) 85%,transparent)}
:root[data-shell='portal'] .omh-pane-dv-bar i{background:color-mix(in srgb,var(--portal-text-primary) 62%,transparent)}
:root[data-shell='portal'] .omh-pane-dv-card[data-tone=ok]{--dv-c:var(--portal-stroke-strong)}
:root[data-shell='portal'] .omh-pane-page{--omh-pg-pad:var(--page-content-inset,1.5rem);--omh-pg-top:var(--portal-page-top);--omh-pg-title-font:var(--portal-font-display);--omh-pg-title-size:var(--portal-type-display-lg-size);--omh-pg-title-weight:var(--portal-weight-light)}
:root[data-shell='portal'] :is(.omh-pane-page-run,.omh-pane-page-link,.omh-pane-page-act,.omh-pane-page-handoff,.omh-pane-dag-open):focus-visible{outline:var(--portal-focus-ring-width) solid var(--portal-focus-ring-color);outline-offset:var(--portal-focus-ring-offset)}
/* Quiet. In the redesigned shell the pane is text on the panel's own surface: no filled box inside the panel, no pill,
   no picture glyph, no tracked capitals, and one typeface (figures keep tabular digits). Colour says two things only:
   the shell's brand for what runs now, its error ink for what failed. Done, waiting and parked are shades of ink. */
:root[data-shell='portal'] .omh-pane-brand{display:none}
:root[data-shell='portal'] .omh-pane-head{height:auto;padding:10px 10px 0}
:root[data-shell='portal'] :is(.omh-pane-state,.omh-pane-state[data-tone]){margin-left:0;padding:0;border-radius:0;font-size:12px;color:var(--portal-text-secondary);background:none}
:root[data-shell='portal'] .omh-pane-chips{gap:0 10px}
:root[data-shell='portal'] .omh-pane-chips [data-slot=badge]{padding:0;border-radius:0;font-size:11px;font-weight:400;color:var(--portal-text-tertiary);background:none}
:root[data-shell='portal'] :is(.omh-pane-section-label,.omh-pane-page-cap){font-family:inherit;font-size:11.5px;font-weight:500;text-transform:none;letter-spacing:0;color:var(--portal-text-tertiary)}
:root[data-shell='portal'] .omh-pane-section-count{font-size:11px}
:root[data-shell='portal'] .omh-pane-notice{padding:0;border-radius:0;background:none}
:root[data-shell='portal'] :is(.omh-pane-catch,.omh-pane-catch[data-tone=warn]){display:block;margin:0;padding:2px 0;border:0;border-radius:0;color:var(--portal-text-secondary);background:none}
:root[data-shell='portal'] .omh-pane-catch[data-tone=warn]{color:var(--portal-text-primary)}
:root[data-shell='portal'] .omh-pane-catch-icon{display:none}
:root[data-shell='portal'] .omh-pane-catch-text{display:block}
:root[data-shell='portal'] .omh-pane-state [data-slot=status-dot]{display:none}
:root[data-shell='portal'] .omh-pane-state-seg+.omh-pane-state-seg::before{content:',';margin:0 4px 0 0;color:inherit}
:root[data-shell='portal'] :is(.omh-pane,.omh-bar,.omh-pane-tip) .omh-pane-mono{font-family:inherit;font-variant-numeric:tabular-nums}
:root[data-shell='portal'] :is(.omh-pane-dv-chip,.omh-pane-dv-legend,.omh-pane-dv-mrow,.omh-pane-dv-layer-name,.omh-pane-dv-tallies){font-family:inherit;font-variant-numeric:tabular-nums}
:root[data-shell='portal'] .omh-pane-bar{height:2px;margin:2px 0 6px;border-radius:0}
:root[data-shell='portal'] :is(.omh-pane-bar-fill,.omh-pane-bar-fill[data-done=true]){border-radius:0;background:var(--portal-text-secondary)}
:root[data-shell='portal'] :is(.omh-pane-phase-count,.omh-pane-phase[data-current=true] .omh-pane-phase-count){padding:0;border-radius:0;font-weight:400;color:var(--portal-text-tertiary);background:none}
:root[data-shell='portal'] .omh-pane-item[data-state=active]{background:none}
:root[data-shell='portal'] .omh-pane-item:not(:last-child)::after{content:none}
:root[data-shell='portal'] .omh-pane-item .omh-pane-item-glyph{background:none;box-shadow:inset 0 0 0 1px var(--portal-stroke-strong)}
:root[data-shell='portal'] .omh-pane-item[data-state=done] .omh-pane-item-glyph{color:var(--portal-text-tertiary);background:none;box-shadow:none}
:root[data-shell='portal'] .omh-pane-item[data-state=active] .omh-pane-item-glyph{color:var(--omh-run);box-shadow:inset 0 0 0 1px currentColor}
:root[data-shell='portal'] .omh-pane-item[data-state=done] .omh-pane-item-label{color:var(--portal-text-tertiary);text-decoration:none}
:root[data-shell='portal'] :is(.omh-pane-item-note,.omh-pane-item-note.omh-pane-warn){padding:0;border-radius:0;background:none}
:root[data-shell='portal'] :is(.omh-pane-dv-runhead,.omh-pane-tok[data-size=big]){margin:0 0 6px;padding:0;border:0;border-radius:0}
:root[data-shell='portal'] .omh-pane-tok[data-size=big] .omh-pane-tok-v{font-size:15px;font-weight:600}
:root[data-shell='portal'] .omh-pane-tok-v{font-size:13px;font-weight:600}
:root[data-shell='portal'] :is(.omh-pane-tok[data-size=big] .omh-pane-dv-stack,.omh-pane-tok .omh-pane-dv-stack){height:2px;border-radius:0}
:root[data-shell='portal'] .omh-pane-dv-card{--dv-c:var(--portal-stroke-strong)}
:root[data-shell='portal'] .omh-pane-dv-card:is([data-tone=ok],[data-tone=warn],[data-tone=error]){--dv-c:var(--portal-stroke-strong)}
:root[data-shell='portal'] .omh-pane-dv-card .omh-pane-dv-title{color:var(--portal-text-primary)}
:root[data-shell='portal'] .omh-pane-dv-card .omh-pane-dv-stack{display:none}
:root[data-shell='portal'] .omh-agent .omh-agent-key{display:none}
:root[data-shell='portal'] .omh-pane-dv-fact-l{font-size:11.5px;text-transform:none;letter-spacing:0;color:var(--portal-text-tertiary)}
:root[data-shell='portal'] .omh-pane-dv-fact-v{font-family:inherit;font-size:13px}
:root[data-shell='portal'] .omh-pane-dv-badge{font-family:inherit;font-weight:500}
:root[data-shell='portal'] .omh-pane-dv-card[data-state=done] .omh-pane-dv-title{color:var(--portal-text-secondary)}
:root[data-shell='portal'] :is(.omh-pane-dv-edge,.omh-pane-dv-tip){--dv-e:var(--portal-stroke-strong)}
:root[data-shell='portal'] :is(.omh-pane-dv-edge,.omh-pane-dv-tip):is([data-tone=done],[data-tone=error]){--dv-e:var(--portal-stroke-strong)}
:root[data-shell='portal'] .omh-pane-dv-layer-tag{font-family:inherit;background:none}
:root[data-shell='portal'] .omh-pane-dv-line{font-family:inherit;font-variant-numeric:tabular-nums}
:root[data-shell='portal'] :is(.omh-pane-page-state,.omh-pane-page-meta,.omh-pane-page-verdict-w,.omh-pane-page-crit-id,.omh-pane-page-crit-w,.omh-pane-page-att-n,.omh-pane-page-att-state,.omh-pane-page-att-when){font-family:inherit;font-variant-numeric:tabular-nums}
:root[data-shell='portal'] .omh-pane-page-handoff{padding:0 0 0 12px;border:0;border-left:1px solid var(--omh-edge);border-radius:0;background:none}
:root[data-shell='portal'] :is(.omh-bar-run,.omh-bar-run:hover){padding:0;border-radius:0;font-family:inherit;font-size:11px;font-variant-numeric:tabular-nums;color:var(--portal-text-tertiary);background:none}
:root[data-shell='portal'] .omh-bar-run:hover{color:var(--portal-text-primary)}
:root[data-shell='portal'] .omh-pane-layout{--omh-pg-list:clamp(240px,23cqi,320px);font-size:var(--portal-type-body-size);line-height:1.5}
:root[data-shell='portal'] :is(.omh-pane-page-head,.omh-pane-page-list){background:var(--portal-page-sidebar-background)}
:root[data-shell='portal'] .omh-pane-page-name{font-family:var(--portal-font-display);font-weight:var(--portal-weight-light);font-size:clamp(1.75rem,4.8cqi,var(--portal-type-display-xl-size));letter-spacing:var(--portal-tracking-display)}
:root[data-shell='portal'] .omh-pane-original{background:var(--portal-surface-brand);color:var(--portal-text-on-brand);border-color:transparent;font-weight:500;padding:8px 14px}
:root[data-shell='portal'] .omh-pane-original:hover{background:var(--portal-surface-brand-hover)}
:root[data-shell='portal'] .omh-pane-progress [data-part=done]{background:var(--portal-status-online)}
:root[data-shell='portal'] .omh-pane-progress [data-part=parked]{background:var(--portal-status-pending)}
:root[data-shell='portal'] .omh-pane-page-run .omh-agent-title{font-size:var(--portal-type-body-size)}
:root[data-shell='portal'] .omh-pane-page-run .omh-agent-glyph{font-size:var(--portal-type-caption-size)}
:root[data-shell='portal'] .omh-pane-page-run[data-state=done] .omh-agent-glyph{color:var(--portal-status-online)}
:root[data-shell='portal'] .omh-pane-page-list .omh-pane-page-cap{margin:14px 2px 7px;font-size:var(--portal-type-caption-size)}
:root[data-shell='portal'] .omh-pane-page-state{font-size:var(--portal-type-caption-size)}
:root[data-shell='portal'] .omh-pane-layout .omh-pane-dv-edge[data-hot=true]{--dv-e:var(--portal-text-brand);stroke-width:2}
:root[data-shell='portal'] .omh-pane-layout .omh-pane-dv-tip[data-hot=true]{--dv-e:var(--portal-text-brand)}
:root[data-shell='portal'] .omh-pane-layout .omh-pane-dv-card[data-state=failed]{--dv-c:var(--portal-status-error-ink)}
:root[data-shell='portal'] .omh-pane-layout .omh-pane-dv-card[data-state=done] .omh-pane-dv-title{color:var(--portal-text-primary)}
:root[data-shell='portal'] .omh-pane-relations .omh-pane-dv-sec-l{font-family:inherit;font-size:12px;letter-spacing:0;text-transform:none}
:root[data-shell='portal'] .omh-pane-page-node .omh-pane-page-handoff{font-size:var(--portal-type-caption-size);padding:4px 0 4px 12px}
:root[data-shell='portal'] .omh-pane-body{font-size:13px}
:root[data-shell='portal'] .omh-pane-body .omh-pane-sec{padding:6px 0 12px}
:root[data-shell='portal'] .omh-pane-body .omh-pane-section{min-height:30px}
:root[data-shell='portal'] .omh-pane-section .omh-pane-section-label{font-size:13px;font-weight:600;color:var(--portal-text-primary)}
:root[data-shell='portal'] .omh-pane-body .omh-pane-section-count{font-size:12px}
:root[data-shell='portal'] .omh-pane-body .omh-pane-dv-card{padding:9px 8px}
:root[data-shell='portal'] .omh-pane-body .omh-pane-dv-title{font-size:12px;font-weight:550}
:root[data-shell='portal'] .omh-pane-body .omh-pane-dv-line{font-size:11.5px}
:root[data-shell='portal'] .omh-pane-body .omh-agent-title{font-size:13px}
:root[data-shell='portal'] .omh-pane-body .omh-pane-brief{font-weight:550;font-size:13px}
:root[data-shell='portal'] .omh-pane-sign{position:absolute;left:11px;top:50%;transform:translateY(-50%);color:var(--portal-text-tertiary)}
:root[data-shell='portal'] .omh-pane-dv-card[data-state=done] .omh-pane-sign{color:var(--portal-status-online)}
:root[data-shell='portal'] .omh-pane-dv-card[data-state=failed] .omh-pane-sign{color:var(--portal-status-error-ink)}
:root[data-shell='portal'] .omh-pane-dv-card[data-state=running] .omh-pane-sign{color:var(--portal-text-brand)}
:root[data-shell='portal'] .omh-pane-dv-card[data-state=waiting] .omh-pane-sign{color:var(--portal-status-attention)}
:root[data-shell='portal'] .omh-pane .omh-pane-dv-card[data-lane]{padding-left:38px}
:root[data-shell='portal'] .omh-pane-dv-card[data-lane] .omh-pane-dv-line{white-space:normal;overflow-wrap:anywhere}
:root[data-shell='portal'] .omh-pane-page-graph .omh-pane-dv-card[data-lane]{gap:3px;padding-top:10px;padding-bottom:10px}
:root[data-shell='portal'] .omh-pane-page-run[data-state=needs_repair] .omh-agent-glyph{color:var(--portal-status-error-ink)}
:root[data-shell='portal'] .omh-pane-page-state.omh-pane-warn{color:var(--portal-status-attention)}
:root[data-shell='portal'] .omh-pane-page-machines:has(select:disabled) .omh-pane-machine-label select{opacity:1;background:none;border:0;padding:0 0 0 4px;appearance:none}
:root[data-shell='portal'] .omh-pane-page-machines:has(select:disabled) .omh-pane-page-act{margin-top:2px}
:root[data-shell='portal'] .omh-pane-page-graph .omh-pane-dv-layer-tag{font-size:11px}
:root[data-shell='portal'] .omh-pane-page-graph .omh-pane-dv-row{margin-bottom:36px}
:root[data-shell='portal'] .omh-pane-page-graph .omh-pane-dv-row:last-child{margin-bottom:0}
:root[data-shell='portal'] .omh-pane-page-graph .omh-pane-dv-edge[data-dim=true]{opacity:.65}
.omh-pane-handoff-fold summary{cursor:pointer;color:var(--ui-text-secondary)}
.omh-pane-handoff-fold summary .omh-pane-page-cap{display:inline-block;font-size:13px;font-weight:550;color:inherit}
.omh-pane-handoff-fold[open] summary{margin-bottom:8px}
.omh-pane-page-verdict .omh-pane-mono{overflow-wrap:anywhere}
.omh-pane-layout .omh-pane-page-node .omh-pane-dv-chip{font-family:inherit}
@container (max-width:360px){
:root[data-shell='portal'] .omh-pane-body .omh-pane-dv-card[data-lane]{padding-left:8px}
:root[data-shell='portal'] .omh-pane-body .omh-pane-sign{display:none}
:root[data-shell='portal'] .omh-pane-body .omh-pane-dv-canvas{padding-right:16px}
}
`

// Appends the pane's stylesheet once and returns its remover. A host with no
// document (the node harness) gets a no-op.
export function injectStyle() {
  if (typeof document === 'undefined') {
    return function () {}
  }
  const existing = document.getElementById(STYLE_ID)
  if (existing) existing.remove()
  const style = document.createElement('style')
  style.id = STYLE_ID
  style.textContent = PANE_CSS
  document.head.append(style)
  return function () {
    style.remove()
  }
}

// ---------------------------------------------------------------------------
// Tree helpers. `node(type, props, children, key)` filters empty children
// and picks jsx/jsxs the way a compiler would.
// ---------------------------------------------------------------------------

function present(child) {
  return child !== null && child !== undefined && child !== false && child !== ''
}
function node(type, props, children, key) {
  const list = (Array.isArray(children) ? children : [children]).filter(present)
  if (list.length === 1) return jsx(type, { ...props, children: list[0] }, key)
  return jsxs(type, { ...props, children: list }, key)
}
function span(className, children, key) {
  return node('span', { className }, children, key)
}
function div(className, children, key) {
  return node('div', { className }, children, key)
}
function toneClass(tone) {
  return tone ? `omh-pane-${tone}` : ''
}

// A model's mark, before its name. Nothing for a model with no known mark: a placeholder dot would be one more
// thing to read that says nothing.
export function ModelMark({ model, provider, named }) {
  const id = modelMarkId(model, provider)
  if (!id) return null
  const mark = MODEL_MARKS[id]
  // Beside a model's full name the mark is decoration: read aloud it would say the company twice. `named` is for
  // the one place the name is cut to its last part.
  const said = named ? { role: 'img', 'aria-label': mark.title } : { 'aria-hidden': 'true' }
  return node(
    'svg',
    { className: 'omh-pane-mark', viewBox: '0 0 24 24', fill: 'currentColor', fillRule: mark.rule || 'evenodd', 'data-mark': id, ...said },
    mark.d.map(function (d, index) {
      return node('path', { d }, null, `p${index}`)
    })
  )
}

// Every hover in the pane, and the status-bar item's, is one card in the app's tooltip layer: a line of text, or a
// head (a mark, a name that may wrap, a figure aside), a mono meta line, label/value rows (a value may carry a muted
// line under it), whatever is drawn under them, and a muted note last. The layer sits outside the pane, so
// `.omh-pane-tip` carries the pane's tokens itself. Whatever hovers next goes through `withTip` too.
function tipCard(card) {
  if (typeof card === 'string') return div('omh-pane-tip-text', card)
  const rows = (card.rows || []).filter(Boolean)
  return div(
    'omh-pane-tip-card',
    [
      card.title
        ? div('omh-pane-tip-head', [card.mark ? span(`omh-pane-tip-mark ${toneClass(card.tone)}`, card.mark, 'mark') : null, span('omh-pane-tip-title', card.title, 'title'), card.aside ? span('omh-pane-tip-aside omh-pane-mono', card.aside, 'aside') : null], 'head')
        : null,
      card.meta ? div('omh-pane-tip-meta omh-pane-mono', card.meta, 'meta') : null,
      rows.length
        ? div(
            'omh-pane-tip-rows',
            rows.flatMap(function (row, index) {
              return [span('omh-pane-tip-k', row[0], `k${index}`), span(`omh-pane-tip-v ${toneClass(row[2])}`, [span('omh-pane-mono', row[1], 'v'), row[3] ? span('omh-pane-tip-sub', row[3], 's') : null], `v${index}`)]
            }),
            'rows'
          )
        : null,
      card.body || null,
      card.note ? div('omh-pane-tip-note', card.note, 'note') : null
    ],
    'card'
  )
}

// `card` is a card's fields, a line of text, or a drawn card; nothing hovers where it is empty.
// How long a hover rests before its card opens: the pane is read by sweeping the pointer over it, and a card that
// opens on every pass covers what the person was reading (owner, 2026-11-22). Moving on from an open card to the
// next still opens it at once (the app's skip delay).
const TIP_DELAY_MS = 750

// A plain element that holds a card takes focus, so a keyboard reaches what only the card says; a button already does.
function withTip(card, child, key) {
  const plain = card && child && (child.type === 'div' || child.type === 'span') && child.props.tabIndex === undefined
  return jsx(Tip, { label: !card ? '' : card.props ? card : tipCard(card), className: 'omh-pane-tip', delayDuration: TIP_DELAY_MS, children: plain ? jsx(child.type, { ...child.props, tabIndex: 0 }, child.key) : child }, key)
}

// The layers the DAG section holds open, for the session and dag run it drew them for. One record for the
// module, not a state per hook: the status item and the pane both call `useHud`, and two answers would be two query
// keys, so two full reads on every poll. The DAG clears it when it unmounts or a new run replaces it.
const dagOpenStore = { key: '', layers: '' }
const dagOpenListeners = new Set()

export function setDagOpen(key, layers) {
  if (dagOpenStore.key === key && dagOpenStore.layers === layers) return
  dagOpenStore.key = key
  dagOpenStore.layers = layers
  dagOpenListeners.forEach(function (listen) {
    listen()
  })
}

function useDagOpen() {
  const [, setSeen] = useState(0)
  useEffect(function () {
    const sync = function () {
      setSeen(function (count) {
        return count + 1
      })
    }
    dagOpenListeners.add(sync)
    return function () {
      dagOpenListeners.delete(sync)
    }
  }, [])
  return dagOpenStore
}

export function hudPickedRun(pick, sessionId, scopeKey) {
  return pick.run && pick.session === (sessionId || '') && JSON.stringify(pick.scope || []) === JSON.stringify(scopeKey) ? pick.run : ''
}

function useHud() {
  const gateway = useValue(host.state.gateway)
  const sessionId = useValue(host.state.focusedStoredSessionId)
  useValue(host.state.focusedSessionOwner || host.state.gateway)
  const scope = focusedHudScope()
  const unresolvedOwner = hudOwnerPending()
  const scopeKey = unresolvedOwner ? ['owner-pending'] : scope ? [scope.connectionId, scope.profile] : []
  // `busy` is the focused chat's turn flag, absent on an older host. A hook
  // cannot be skipped, so there the read lands on the gateway atom and its
  // value is ignored.
  const busyRead = useValue(host.state.busy || host.state.gateway)
  const busy = host.state.busy ? busyRead === true : false
  // The dag run the person switched to, kept for the session they switched it in; none follows the newest run.
  const [pick, setPick] = useState({ session: '', run: '' })
  const dagRun = hudPickedRun(pick, sessionId, scopeKey)
  // The layers the DAG section holds open, for the session and run it drew them for; a new set is asked for at once.
  const opened = useDagOpen()
  const openKey = `${scope ? `${JSON.stringify(scopeKey)}:` : ''}${sessionId || ''}|${dagRun}`
  const dagOpen = opened.key === openKey ? opened.layers : ''
  const query = useQuery({
    queryKey: [PLUGIN_ID, 'hud', sessionId || '', dagRun, dagOpen].concat(scopeKey),
    queryFn: function () {
      return fetchHud(sessionId, dagRun, dagOpen, scope)
    },
    refetchInterval: pollInterval(busy),
    enabled: gateway === 'open' && !unresolvedOwner,
    // The last answer stays on screen while a refetch is in flight and across
    // a switch of dag run, so the pane never blanks between polls. Across a
    // switch of session it does not: another chat's plan, catches and DAG are
    // not this one's, so the sections read as pending until this chat's lands.
    placeholderData: function (previous, before) {
      return before && before.queryKey[2] === (sessionId || '') && JSON.stringify(before.queryKey.slice(5)) === JSON.stringify(scopeKey) ? previous : undefined
    }
  })
  return {
    gateway,
    sessionId,
    dagRun,
    pickDagRun: function (run) {
      setPick({ session: sessionId || '', run, scope: scopeKey })
    },
    openDagLayers: function (layers) {
      setDagOpen(layers ? openKey : '', layers)
    },
    data: unresolvedOwner ? undefined : query.data,
    error: unresolvedOwner ? new Error(t('machineOwnerPending')) : query.error,
    receivedAt: Number.isFinite(query.dataUpdatedAt) ? query.dataUpdatedAt : 0
  }
}

// A one-second clock, ticking only while a running row exists so its elapsed
// time moves between polls; disposed with the component.
function useClock(running) {
  const [now, setNow] = useState(function () {
    return Date.now()
  })
  useEffect(
    function () {
      if (!running) return undefined
      const timer = setInterval(function () {
        setNow(Date.now())
      }, 1000)
      return function () {
        clearInterval(timer)
      }
    },
    [running]
  )
  return now
}

// ---------------------------------------------------------------------------
// Pane sections
// ---------------------------------------------------------------------------

// `OMH  2 running`: the brand, its version in the tooltip, and one state. An
// idle pane draws no dot; a running or blocked one draws the dot in that
// state's colour.
// The host's StatusDot tones (`good|muted|warn|bad`) for the pane's state tones.
const DOT_TONES = { accent: 'good', warn: 'warn', error: 'bad' }

function Header({ model }) {
  const payload = model.payload
  const segments = payload ? headerSegments(payload) : model.status ? [{ text: model.status, tone: 'tertiary' }] : []
  const tone = payload ? stateTone(payload) : 'tertiary'
  const brand = span('omh-pane-brand', t('brand'))
  return div('omh-pane-head', [
    payload ? withTip({ title: t('brandName'), aside: paneVersion(payload) }, brand, 'brand') : brand,
    segments.length
      ? withTip(
          payload ? statusCard(statusParts(payload)) : '',
          node('div', { className: 'omh-pane-state', 'data-tone': tone }, [
          tone === 'tertiary' ? null : jsx(StatusDot, { tone: DOT_TONES[tone] || 'good' }),
          span(
            'omh-pane-state-text',
            segments.map(function (segment, index) {
              return span(`omh-pane-state-seg ${toneClass(segment.tone)}`, segment.text, `seg-${index}`)
            })
          )
        ]),
          'state'
        )
      : null
  ])
}

// What a badge's symbols stand for, where it has any: the board's queue, the tool calls still open.
function chipCard(key, payload) {
  if (key === 'board') {
    const board = payload.kanban || {}
    return {
      title: t('tipBoard'),
      rows: [
        ['○ ' + t('tipQueued'), `${Number(board.queued) || 0}`],
        ['● ' + t('tipRunning'), `${Number(board.running) || 0}`, 'accent'],
        ['▲ ' + t('tipBlocked'), `${Number(board.blocked) || 0}`, exceeds(Number(board.blocked) || 0, 0) ? 'warn' : '']
      ]
    }
  }
  if (key === 'tools') {
    const activity = payload.activity || {}
    return {
      title: t('tipTools'),
      rows: [
        ['⚙ ' + t('tipOpenCalls'), `${Number(activity.open_call_count) || 0}`],
        [t('tipOldest'), elapsedText(activity.oldest_open_elapsed_seconds) || '0s']
      ]
    }
  }
  return null
}

function Chips({ payload }) {
  const chips = chipList(payload)
  if (!chips.length) return null
  return div(
    'omh-pane-chips',
    chips.map(function (chip) {
      const card = chipCard(chip.key, payload)
      const badge = jsx(Badge, { variant: chip.variant, size: 'xs', children: chip.text }, card ? undefined : chip.key)
      return card ? withTip(card, node('span', { className: 'omh-pane-chip-tip' }, badge), chip.key) : badge
    })
  )
}

// `PLAN  Desktop check          2/6`: a fold mark, the small label, an
// optional title, the count at the right edge, a control after it. The label
// side is the button that folds the section; the control is its own.
function SectionHeader({ label, title, count, countClass, column, control, open, onFold }) {
  const fold = typeof onFold === 'function'
  const head = [
    fold ? span('omh-pane-section-fold', open === false ? '▸' : '▾', 'fold') : null,
    span('omh-pane-section-label', label, 'label'),
    title ? span('omh-pane-section-title', title, 'title') : null,
    count ? span(`omh-pane-section-count ${countClass || ''}`, count, 'count') : null
  ]
  return node('div', { className: 'omh-pane-section', 'data-column': column || 'full', 'data-open': open === false ? 'false' : 'true' }, [
    fold
      ? withTip(
          t('foldToggle'),
          node('button', {
            type: 'button',
            className: 'omh-pane-section-toggle',
            'aria-expanded': open !== false,
            onClick: function () {
              onFold(open === false)
            }
          }, head),
          'toggle'
        )
      : node('span', { className: 'omh-pane-section-toggle' }, head, 'toggle'),
    control || null
  ])
}

// Whether the person keeps a section open, remembered across polls and windows.
function useFold(id) {
  const [open, setOpen] = useState(function () {
    const kept = readStore(FOLD_STORE)[id]
    return typeof kept === 'boolean' ? kept : startsOpen(id, redesignedShell())
  })
  return [
    open,
    function (next) {
      setOpen(next)
      writeStore(FOLD_STORE, { ...readStore(FOLD_STORE), [id]: next })
    }
  ]
}

// The one line a section says when it has nothing to show, or cannot vouch for what it would.
function EmptyLine({ title, description, tone }) {
  return node('div', { className: `omh-pane-empty${tone ? ` omh-pane-empty-${tone}` : ''}` }, [
    span('omh-pane-empty-title', title, 'title'),
    description ? span('omh-pane-empty-text', description, 'text') : null
  ])
}

// A section of the pane: its header, then its body while it is open. `state`
// is `pending` while this chat's poll has not landed, `unavailable` where the
// reader cannot answer; both draw the same line in every section, in place of
// a body built from data the pane cannot vouch for.
function Section({ id, label, title, count, countClass, control, state, empty, summary, lead, children }) {
  const [open, setOpen] = useFold(id)
  let body = null
  if (open) {
    if (state === 'pending') body = div('omh-pane-block', jsx(Skeleton, { className: 'omh-pane-skeleton', style: { width: '60%' } }), `${id}-body`)
    else if (state === 'unavailable') body = div('omh-pane-block', jsx(EmptyLine, { title: t('sectionUnavailable'), tone: 'quiet' }), `${id}-body`)
    else if (empty) body = div('omh-pane-block', jsx(EmptyLine, empty), `${id}-body`)
    else body = div('omh-pane-block', children, `${id}-body`)
  }
  return node('section', { className: 'omh-pane-sec', 'data-section': id, 'data-open': open ? 'true' : 'false' }, [
    jsx(
      SectionHeader,
      {
        label,
        title: state ? '' : title,
        // Folded, a section that has a summary says it where its count stands, and keeps its control for when it is open.
        count: state === 'pending' ? t('sectionPending') : state ? '' : !open && summary ? summary : count,
        countClass,
        control: state || (!open && summary) ? null : control,
        open,
        onFold: setOpen
      },
      `${id}-head`
    ),
    state ? null : lead,
    body
  ])
}

function CatchesSection({ payload, state }) {
  const found = catchRows(payload)
  return jsx(Section, {
    id: 'catches',
    label: t('sectionCatches'),
    count: found.length ? `${found.length}` : '',
    countClass: 'omh-pane-mono',
    state,
    empty: found.length ? null : { title: t('catchesEmpty') },
    children: found.map(function (row) {
      return node('div', { className: 'omh-pane-catch', 'data-tone': row.tone }, [span('omh-pane-catch-icon', row.emoji, 'icon'), span('omh-pane-catch-text', row.text, 'text')], `catch-${row.seq}`)
    })
  })
}

function PlanItem({ item, live, unchanged }) {
  const state = itemState(item)
  const glyphTone = state === 'active' ? (live ? 'accent' : 'warn') : state === 'pending' ? 'tertiary' : 'muted'
  const reason = reasonOf(item)
  const depth = depthOf(item)
  const notes = []
  // Each note is its own line under the text, and a sibling of the label: a
  // text decoration propagates to descendants and cannot be undone below,
  // so the strike lives on the label alone.
  if (reason && state === 'skipped') notes.push(div('omh-pane-item-note', t('planNoteSkipped', { reason }), 'reason'))
  else if (reason) notes.push(div('omh-pane-item-note omh-pane-warn', t('planNoteWaiting', { reason }), 'reason'))
  if (state === 'active' && !live && unchanged) notes.push(div('omh-pane-item-note', t('planNoteUnchanged', { age: unchanged }), 'unchanged'))
  return node('div', { className: 'omh-pane-item', 'data-state': state }, [
    span(`omh-pane-item-glyph ${toneClass(glyphTone)}`, itemGlyph(item)),
    node('span', { className: 'omh-pane-item-text', style: depth ? { paddingLeft: `${depth * 0.6}rem` } : undefined }, [
      span('omh-pane-item-label', safeText(item.text), 'label'),
      ...notes
    ])
  ])
}

function planLiveness(payload) {
  const activity = payload.activity || {}
  return activity.post_tool_call_observed ? !!activity.live : true
}

// A plan Hermes' todo_list holds: its steps are in the composer, so the
// section keeps the open items carrying a reason and the stall finding, and
// with neither says where the steps are.
function nativePlanBody(payload, todo) {
  const items = Array.isArray(todo.items) ? todo.items : []
  const waiting = items.filter(function (item) {
    return item.state !== 'done' && reasonOf(item)
  })
  const unchanged =
    todo.status === 'established' && todo.stall && todo.stall.status === 'unchanged' && Number.isFinite(todo.updated_age_seconds)
      ? elapsedText(Math.max(0, todo.updated_age_seconds))
      : ''
  const live = planLiveness(payload)
  const shown = waiting.map(function (item, index) {
    return jsx(PlanItem, { item, live, unchanged }, `native-${index}`)
  })
  const anyActive = waiting.some(function (item) {
    return item.state === 'active'
  })
  if (unchanged && !anyActive) shown.push(div('omh-pane-fold', t('planNoteUnchanged', { age: unchanged }), 'native-unchanged'))
  if (!shown.length) shown.push(div('omh-pane-fold', t('planNativeHeld'), 'native-held'))
  return {
    title: t('planNativeTitle'),
    count: waiting.length ? t('planWaiting', { count: waiting.length }) : '',
    countClass: 'omh-pane-warn',
    children: shown
  }
}

function omhPlanBody(payload, todo) {
  const progress = planProgress(todo)
  const items = Array.isArray(todo.items) ? todo.items : []
  const window = planWindow(items)
  const folds = foldLabels(items, window)
  const groups = planGroups(items.slice(window.start, window.end))
  const currentPhase = safeText(todo.display_phase)
  const live = planLiveness(payload)
  const unchanged =
    todo.stall && todo.stall.status === 'unchanged' && Number.isFinite(todo.updated_age_seconds) ? elapsedText(Math.max(0, todo.updated_age_seconds)) : ''
  const shown = []
  if (folds.earlier) shown.push(div('omh-pane-fold', folds.earlier, 'earlier'))
  groups.forEach(function (group, groupIndex) {
    const itemNodes = group.items.map(function (item, index) {
      return jsx(PlanItem, { item, live, unchanged }, `${groupIndex}-${index}`)
    })
    if (!group.phase) {
      shown.push(div('omh-pane-plan-items', itemNodes, `${groupIndex}-items`))
      return
    }
    // Every phase is its own header row with its own done/total, and its
    // items hang under it behind a left rule: the structure the TUI keeps,
    // drawn as an outline rather than a column.
    const phaseDone = countOf(group.items, function (item) {
      return item.state === 'done'
    })
    shown.push(
      node(
        'div',
        { className: 'omh-pane-phase', 'data-current': group.phase === currentPhase ? 'true' : 'false' },
        [span('omh-pane-phase-name', group.phase), span('omh-pane-phase-count omh-pane-mono', `${phaseDone}/${group.items.length}`)],
        `${groupIndex}-phase`
      )
    )
    shown.push(div('omh-pane-phase-items', itemNodes, `${groupIndex}-items`))
  })
  if (folds.later) shown.push(div('omh-pane-fold', folds.later, 'later'))
  return {
    title: safeText(todo.title),
    count: planCountText(todo),
    countClass: 'omh-pane-mono',
    children: [
      node(
        'div',
        { className: 'omh-pane-bar' },
        node('div', {
          className: 'omh-pane-bar-fill',
          'data-done': progress.allDone ? 'true' : 'false',
          style: { width: `${progress.percent}%` }
        }),
        'plan-bar'
      ),
      ...shown
    ]
  }
}

// The plan as it stands now: a snapshot, unlike CATCHES, which keeps what happened.
function PlanSection({ payload, state }) {
  const todo = (payload && payload.todo) || {}
  const declared = todo.status === 'established' || todo.status === 'all_done'
  const body = !declared ? null : todo.source === NATIVE_TODO_SOURCE ? nativePlanBody(payload, todo) : omhPlanBody(payload, todo)
  return jsx(Section, {
    id: 'plan',
    label: t('sectionPlan'),
    state,
    empty: body ? null : { title: t('planEmptyTitle'), description: t('planEmptyDescription') },
    ...(body || {})
  })
}

// ---------------------------------------------------------------------------
// The DAG view's parts: the figures strip, a card per lane with its edges, the
// open lane's detail and the run's stats. State lives in DagView alone (the
// open lane, the highlight, the stats fold); the polled payload only feeds it.
// Nothing here scrolls sideways or listens for a gesture, and no touch-action
// is set, so the host's own sideways swipe always reaches the app.
// ---------------------------------------------------------------------------

const USAGE_KEYS = [
  ['read', 'cr', 'dgCacheRead'],
  ['input', 'in', 'dgInput'],
  ['write', 'cw', 'dgCacheWrite']
]
const ARROW_PX = 7
const BEND_PX = 6

// The prompt's split as a ring: cache read, uncached input, cache write.
function UsageRing({ usage, size }) {
  const total = promptTokens(usage)
  const stroke = Math.max(3, size / 5)
  const radius = (size - stroke) / 2
  const circumference = 2 * Math.PI * radius
  const mid = size / 2
  let offset = 0
  const arcs = []
  USAGE_KEYS.forEach(function (key) {
    const count = usage[key[0]]
    if (!exceeds(count, 0) || !exceeds(total, 0)) return
    const length = (count / total) * circumference
    arcs.push(
      node(
        'circle',
        {
          className: `omh-pane-dv-arc omh-pane-dv-${key[1]}`,
          cx: mid,
          cy: mid,
          r: radius,
          strokeWidth: stroke,
          strokeDasharray: `${length.toFixed(2)} ${(circumference - length).toFixed(2)}`,
          strokeDashoffset: (-offset).toFixed(2),
          transform: `rotate(-90 ${mid} ${mid})`
        },
        [],
        key[1]
      )
    )
    offset += length
  })
  return node('svg', { className: 'omh-pane-dv-ring', width: size, height: size, viewBox: `0 0 ${size} ${size}`, 'aria-hidden': 'true' }, [
    node('circle', { className: 'omh-pane-dv-track', cx: mid, cy: mid, r: radius, strokeWidth: stroke }, [], 'track'),
    ...arcs
  ])
}

// The thin bar under a card (and over the detail): the same split, output last.
function UsageStack({ usage, big }) {
  return node(
    'div',
    { className: `omh-pane-dv-stack${big ? ' omh-pane-dv-big' : ''}` },
    [
      ['cr', usage.read],
      ['in', usage.input],
      ['cw', usage.write],
      ['out', usage.output]
    ].map(function (part) {
      return node('i', { className: `omh-pane-dv-${part[0]}`, style: { flexGrow: part[1] } }, [], part[0])
    })
  )
}

const TOKEN_PARTS = USAGE_KEYS.concat([['output', 'out', 'dgOutput']])

function figure(value, label, key) {
  return span('omh-pane-fig', [span('omh-pane-fig-v omh-pane-mono', value, 'v'), label ? span('omh-pane-fig-l', label, 'l') : null], key)
}

// Token use, what the reader looks at first (owner, 2026-11-22): the total large, the cache hit beside it and the
// caller's figures at the end, the split as one bar, and with `split` each part's count under it in the bar's colours;
// `pace` is one more row of label and value under them. The rest is the hover card.
function TokenFigures({ size, usage, total, cache, aside, split, pace, card }) {
  const after = (aside || []).filter(Boolean)
  const parts = usage && split
    ? TOKEN_PARTS.flatMap(function (part) {
        return [
          node('span', { className: `omh-pane-tok-k omh-pane-dv-${part[1]}` }, [span('omh-pane-dv-swatch', '', 's'), span('', t(part[2]), 'l')], `k-${part[0]}`),
          span('omh-pane-tok-n omh-pane-mono', tokenCountText(usage[part[0]]) || '0', `n-${part[0]}`)
        ]
      })
    : []
  // In the split's own grid, so its labels and figures stand in the split's columns.
  const paced = (pace || []).flatMap(function (item, index) {
    return [span('omh-pane-tok-k omh-pane-tok-pace', item.label, `pk${index}`), span('omh-pane-tok-n omh-pane-mono omh-pane-tok-pace', item.value, `pn${index}`)]
  })
  return withTip(
    card,
    node('div', { className: 'omh-pane-tok', 'data-size': size }, [
      div('omh-pane-tok-top', [
        span('omh-pane-tok-v omh-pane-mono', tokensText(total), 'v'),
        span('omh-pane-tok-u', t('figTokens'), 'u'),
        cache ? figure(cache, t('figCache'), 'cache') : null,
        after.length ? span('omh-pane-tok-aside', after.map(function (item, index) { return figure(item.value, item.label, `a${index}`) }), 'aside') : null
      ], 'top'),
      usage ? jsx(UsageStack, { usage }, 'stack') : null,
      parts.length || paced.length
        ? div('omh-pane-tok-split', parts.concat(parts.length && paced.length ? [span('omh-pane-tok-rule', '', 'rule')] : [], paced), 'split')
        : null
    ])
  )
}

function DagFigures({ dag }) {
  const total = dag.total
  // A share names the whole run, the lanes the reader cut included: `47/500 nodes priced`, not `47/47`.
  const lanes = dag.all.length + dag.hidden
  const prompt = promptTokens(total)
  // Nothing counted and nothing timed: no line of dashes.
  if (!exceeds(allTokens(total), 0) && !dag.timed) return null
  return jsx(TokenFigures, {
    size: 'mid',
    usage: exceeds(allTokens(total), 0) ? total : null,
    total: allTokens(total),
    cache: exceeds(prompt, 0) ? percentText(cacheHit(total)) : '',
    aside: [total.priced ? { value: sumCostText(total) } : null, dag.timed ? { value: elapsedText(dag.seconds), label: t('figNodeTime') } : null],
    card: {
      title: t('sectionDag'),
      aside: t('figNodes', { count: lanes }),
      rows: [
        [t('dgTokens'), tokensText(allTokens(total)), null, total.lanes ? t('dgTokensSub', { out: tokenCountText(total.output), prompt: tokenCountText(prompt) }) : ''],
        [t('dgCacheHit'), percentText(cacheHit(total)), null, exceeds(prompt, 0) ? t('dgCacheHitSub', { read: tokenCountText(total.read), prompt: tokenCountText(prompt) }) : ''],
        [t('dgCost'), sumCostText(total), null, total.lanes ? t('dgCostSub', { priced: total.priced, total: lanes }) : t('dgCostNone')],
        [t('dgNodeTime'), dag.timed ? elapsedText(dag.seconds) : '—', null, dag.timed ? t('dgNodeTimeSub', { count: dag.timed, total: lanes }) : '']
      ],
      body: exceeds(allTokens(total), 0) ? jsx(UsageStack, { usage: total }, 'stack') : null,
      note: t('dgNote')
    }
  })
}

function routeText(lane) {
  const model = lane.model ? `${lane.model}${lane.effort ? `:${lane.effort}` : ''}` : ''
  return [lane.category, model].filter(Boolean).join(' · ') || '—'
}

// An outside lane as a row, in the AGENTS rows' shape: glyph, title, session; route, state, time.
function OutsideRow({ dag, lane, picked, onPick }) {
  const output = exceeds(lane.usage.output, 0) ? `↓${tokensText(lane.usage.output)}` : ''
  return withTip(
    laneTip(dag, lane),
    node(
    'button',
    {
      type: 'button',
      className: 'omh-agent omh-pane-dv-orow',
      'data-lane': lane.id,
      'aria-pressed': picked,
      onClick: function () {
        onPick(picked ? '' : lane.id)
      }
    },
    [
      span(`omh-agent-glyph ${toneClass(lane.tone)}`, lane.glyph),
      span('omh-agent-title', lane.title),
      span('omh-agent-id omh-pane-mono', output),
      node('div', { className: 'omh-agent-sub' }, [
        span('omh-agent-route omh-pane-mono', [jsx(ModelMark, { model: lane.model }, 'mark'), routeText(lane)]),
        span(`omh-agent-state ${toneClass(lane.tone)}`, quietWord(lane.state, lane.word)),
        span('omh-agent-figure omh-pane-mono', lane.elapsed === null ? '' : elapsedText(lane.elapsed))
      ])
    ]
  )
  )
}

const STEP_STATUSES = ['parked', 'blocked', 'ready', 'held']

function stepWord(lane) {
  return STEP_STATUSES.includes(lane.status) ? reviewState(lane.status) : lane.word
}

// In the Portal shell a row pairs a sign with a readable state, even without token or time figures.
function stepSign(lane) {
  const drawing = {
    done: 'M4 10l4 4 8-8',
    running: 'M10 3a7 7 0 1 1-7 7M10 7v3l2 1',
    failed: 'M7 7l6 6m0-6-6 6',
    interrupted: 'M7 7h6v6H7z',
    waiting: 'M10 5v5l3 2',
    dispatched: 'M5 10h10m-4-4 4 4-4 4'
  }
  const path = drawing[lane.state] || 'M6 10h8'
  return node('svg', {
    viewBox: '0 0 20 20', width: 18, height: 18, className: 'omh-pane-sign', fill: 'none',
    stroke: 'currentColor', strokeWidth: 1.65, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true
  }, [
    lane.state === 'running' ? null : jsx('circle', { cx: 10, cy: 10, r: 8, opacity: 0.8 }, 'ring'),
    jsx('path', { d: path }, 'state')
  ], 'sign')
}

function LaneCard({ dag, lane, picked, dim, compact, onPick }) {
  const portal = redesignedShell()
  const line = laneStatus(lane)
  const label = line.slice(lane.glyph.length).trim()
  const readable = lane.state === 'waiting' && lane.waits ? label : [stepWord(lane), GLYPH_SAYS.has(lane.state) ? label : ''].filter(Boolean).join(' · ')
  const named = lane.tone === 'accent' || lane.tone === 'error' ? toneClass(lane.tone) : lane.state === 'waiting' ? 'omh-pane-secondary' : ''
  // The card keeps the name, the state and the usage bar; route, upstream and figures are in its hover card.
  return withTip(
    laneTip(dag, lane),
    node(
      'button',
      {
        type: 'button',
        className: `omh-pane-dv-card${picked ? ' omh-pane-dv-picked' : ''}${dim ? ' omh-pane-dv-dim' : ''}`,
        'data-lane': lane.id,
        'data-tone': lane.border,
        'data-state': lane.state,
        'data-marked': modelMarkId(lane.model) ? 'true' : undefined,
        'aria-pressed': picked,
        onClick: function () {
          onPick(picked ? '' : lane.id)
        }
      },
      [
        portal ? stepSign(lane) : null,
        span(`omh-pane-dv-title ${named}`, lane.title),
        span(`omh-pane-dv-line omh-pane-dv-wrap ${toneClass(lane.tone)}`, portal ? readable : line),
        // the model the node went out on, in the card's corner: the route is OMH's choice, and the card says it
        lane.model ? jsx(ModelMark, { model: lane.model }, 'mark') : null,
        compact ? null : jsx(UsageStack, { usage: lane.usage })
      ]
    )
  )
}

// A lane's card, wherever the lane is drawn: its state, layer and route, its clocks where the timeline knows them,
// its tokens, cache and cost, what it waited on, and the first lines of what it returned.
function laneTip(dag, lane, clocks) {
  const usage = lane.usage
  const prompt = promptTokens(usage)
  const when = clocks ? clocks.when : null
  const effort = lane.effort && lane.effort !== '?' ? lane.effort : ''
  const layer = Number.isInteger(lane.layer) && !lane.outside ? t('dgLayerShort', { count: lane.layer + 1 }) : t('dgOutsideShort')
  const after = lane.outside
    ? []
    : lane.parents.map(function (id) {
        return dag.index[id] ? dag.index[id].title : id
      })
  const drawn = [
    clocks && clocks.track ? clocks.track : null,
    after.length ? div('omh-pane-tip-after', t('dgAfter', { nodes: after.join(', ') }), 'after') : null,
    exceeds(allTokens(usage), 0) ? jsx(UsageStack, { usage }, 'stack') : null,
    lane.summary ? div('omh-pane-tip-summary', lane.summary, 'summary') : null
  ].filter(Boolean)
  return {
    mark: lane.glyph,
    tone: lane.tone,
    title: lane.title,
    aside: when ? elapsedText(when.end - when.start) : lane.elapsed === null ? stepWord(lane) : elapsedText(lane.elapsed),
    meta: [layer, lane.category, lane.model ? (effort ? `${lane.model}:${effort}` : lane.model) : ''].filter(Boolean).join(' · '),
    rows: [
      when ? [t('dgStartedAt'), clockText(when.start, clocks.withDay)] : null,
      when ? [t('dgEndedAt'), when.open ? t('dgNow') : clockText(when.end, clocks.withDay)] : null,
      clocks && clocks.gap ? [t('dgWaitLabel'), elapsedText(clocks.gap.seconds), 'warn'] : null,
      usage.reported ? [t('dgTokens'), tokensText(allTokens(usage)), null, t('dgTokensSub', { out: tokenCountText(usage.output), prompt: tokenCountText(prompt) })] : null,
      exceeds(prompt, 0) ? [t('dgCacheHit'), percentText(cacheHit(usage))] : null,
      usage.cost !== null ? [t('dgCost'), costText(usage.cost, usage.estimated, usage.partial)] : usage.seen ? [t('dgCost'), t('dgUnpriced'), 'muted'] : null
    ],
    body: drawn.length ? div('omh-pane-tip-stack', drawn, 'drawn') : null
  }
}

// Where each edge runs, measured from the cards as laid out: out of a card's
// foot, along a lane of the gap, into the next card's head. Every edge has a
// port of its own on each card it touches and a lane of its own in its gap, so
// no two edges lie on one line; where they must meet they cross. An edge over
// a skipped line (a line, not a layer: a wrapped row is two lines) runs down a
// gutter column of its own in the right-hand margin. `tone` is the state of
// the pair it joins.
const LANE_PAD = 6 // the room a lane keeps from a card's foot and from the arrow
const LANE_STEP = 8 // the most apart two lanes of a gap sit
const GUTTER_STEP = 4 // the cells between two gutter columns
const PORT_STEP = 10 // the most apart two ports on one card sit; they share the middle of the card's width
const MAX_PERMUTED = 7 // ponytail: past this many lanes in one gap the order they came in stands

// The path through `pts` (axis-aligned runs) with its turns rounded by `r`, or less where a run is short.
function roundedPath(pts, r) {
  const kept = pts.filter(function (pt, i) {
    return i === 0 || pt[0] !== pts[i - 1][0] || pt[1] !== pts[i - 1][1]
  })
  let d = `M${kept[0][0]} ${kept[0][1]}`
  for (let i = 1; exceeds(kept.length, i + 1); i += 1) {
    const [px, py] = kept[i - 1]
    const [x, y] = kept[i]
    const [nx, ny] = kept[i + 1]
    const k = Math.min(r, (Math.abs(x - px) + Math.abs(y - py)) / 2, (Math.abs(nx - x) + Math.abs(ny - y)) / 2)
    d += ` L${x - Math.sign(x - px) * k} ${y - Math.sign(y - py) * k} Q${x} ${y} ${x + Math.sign(nx - x) * k} ${y + Math.sign(ny - y) * k}`
  }
  const last = kept[kept.length - 1]
  return `${d} L${last[0]} ${last[1]}`
}

// The segments of one piece of an edge inside a gap, its lane (if it has one) at `y`.
function pieceSegments(piece, y, top, bottom) {
  if (piece.fixed) return [{ x: piece.tx, y0: top, y1: bottom, v: true, piece }]
  return [
    { x: piece.tx, y0: top, y1: y, v: true, from: piece.srcTop ? piece.edge.from : null, piece },
    { y, x0: Math.min(piece.tx, piece.bx), x1: Math.max(piece.tx, piece.bx), v: false, piece },
    { x: piece.bx, y0: y, y1: bottom, v: true, to: piece.dstBottom ? piece.edge.to : null, piece }
  ]
}

// How badly two segments of different edges read as one: a stretch of the same column is heavy (unless both leave
// one source or both enter one target, which is a merge), a crossing is light.
function segmentClash(a, b) {
  if (a.v && b.v) {
    if (exceeds(0.5, Math.abs(a.x - b.x))) {
      const overlap = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0)
      if (!exceeds(overlap, 0.5)) return 0
      return (a.from && a.from === b.from) || (a.to && a.to === b.to) ? 0 : 50
    }
    return 0
  }
  if (a.v === b.v) return 0
  const v = a.v ? a : b
  const h = a.v ? b : a
  return exceeds(v.x, h.x0 + 0.5) && exceeds(h.x1 - 0.5, v.x) && exceeds(h.y, v.y0 + 0.5) && exceeds(v.y1 - 0.5, h.y) ? 1 : 0
}

// The lanes of one gap, top to bottom, in the order that clashes least.
function laneOrder(pieces, fixed, top, bottom, laneY) {
  if (!exceeds(pieces.length, 1) || exceeds(pieces.length, MAX_PERMUTED)) return pieces
  const standing = fixed.flatMap(function (piece) {
    return pieceSegments(piece, 0, top, bottom)
  })
  let best = pieces
  let bestCost = Infinity
  function cost(order) {
    const segs = order.flatMap(function (piece, i) {
      return pieceSegments(piece, laneY(i, order.length), top, bottom)
    })
    const all = segs.concat(standing)
    let sum = 0
    for (let i = 0; exceeds(segs.length, i); i += 1) {
      for (let j = i + 1; exceeds(all.length, j); j += 1) {
        if (all[j].piece.edge !== segs[i].piece.edge) sum += segmentClash(segs[i], all[j])
      }
    }
    return sum
  }
  function walk(rest, done) {
    if (!rest.length) {
      const c = cost(done)
      if (exceeds(bestCost, c)) {
        best = done
        bestCost = c
      }
      return
    }
    rest.forEach(function (piece, i) {
      walk(rest.slice(0, i).concat(rest.slice(i + 1)), done.concat([piece]))
    })
  }
  walk(pieces, [])
  return best
}

function edgeLines(canvas, dag, pick, lit) {
  const box = canvas.getBoundingClientRect()
  const at = {}
  canvas.querySelectorAll('[data-lane]').forEach(function (card) {
    const r = card.getBoundingClientRect()
    at[card.getAttribute('data-lane')] = { x: Math.round(r.left - box.left), y: Math.round(r.top - box.top), w: Math.round(r.width), h: Math.round(r.height) }
  })
  // A layer's row wraps when its cards do not fit the width, so one layer can sit on several lines.
  const lineOf = {}
  const lineTop = []
  const lineBottom = []
  let line = -1
  let seenTop = -Infinity
  Object.keys(at)
    .sort(function (a, b) {
      return at[a].y - at[b].y
    })
    .forEach(function (id) {
      if (exceeds(at[id].y - seenTop, 4)) {
        line += 1
        seenTop = at[id].y
        lineTop[line] = at[id].y
        lineBottom[line] = at[id].y + at[id].h
      }
      lineOf[id] = line
      lineBottom[line] = Math.max(lineBottom[line], at[id].y + at[id].h)
    })
  const width = Math.round(box.width)
  const routes = []
  dag.edges.forEach(function (edge) {
    const a = at[edge.from]
    const b = at[edge.to]
    if (!a || !b) return
    const la = lineOf[edge.from]
    const lb = lineOf[edge.to]
    const down = exceeds(lb, la)
    const skip = exceeds(lb - la, 1)
    const x1 = a.x + Math.round(a.w / 2)
    const x2 = down ? b.x + Math.round(b.w / 2) : x1
    routes.push({ edge, la, lb, down, skip, x1, x2, yf: a.y + a.h, yt: b.y, gx: 0, lanes: {} })
  })
  const outs = {}
  const ins = {}
  routes.forEach(function (r) {
    outs[r.edge.from] = (outs[r.edge.from] || []).concat([r])
    if (r.down) ins[r.edge.to] = (ins[r.edge.to] || []).concat([r])
  })
  // Ports run in the order of the cards at the other end, so edges that can stay apart do.
  function assignPorts(group, otherEnd, field) {
    Object.keys(group).forEach(function (id) {
      const list = group[id].slice().sort(function (p, q) {
        return at[otherEnd(p)].x - at[otherEnd(q)].x
      })
      const step = Math.min(PORT_STEP, (at[id].w * 0.6) / Math.max(list.length - 1, 1))
      list.forEach(function (r, i) {
        r[field] = at[id].x + Math.round(at[id].w / 2 + (i - (list.length - 1) / 2) * step)
      })
    })
  }
  assignPorts(outs, function (r) {
    return r.edge.to
  }, 'x1')
  assignPorts(ins, function (r) {
    return r.edge.from
  }, 'x2')
  routes.forEach(function (r) {
    if (!r.down) r.x2 = r.x1
  })
  const skips = routes.filter(function (r) {
    return r.skip
  })
  const gutterStep = Math.min(GUTTER_STEP, Math.max(1, Math.floor(22 / Math.max(skips.length - 1, 1))))
  skips.forEach(function (r, i) {
    r.gx = width - 6 - gutterStep * i
  })
  // What each gap (the space under line g) holds: edges that turn take a lane, the others stand.
  const gaps = {}
  function put(g, piece) {
    if (!gaps[g]) gaps[g] = { lanes: [], fixed: [] }
    gaps[g][piece.fixed ? 'fixed' : 'lanes'].push(piece)
  }
  routes.forEach(function (r) {
    if (!r.down) return
    const edge = r.edge
    if (!r.skip) {
      if (exceeds(1, Math.abs(r.x2 - r.x1))) put(r.la, { edge, route: r, fixed: true, tx: r.x1, bx: r.x1 })
      else put(r.la, { edge, route: r, slot: 'a', tx: r.x1, bx: r.x2, srcTop: true, dstBottom: true })
      return
    }
    put(r.la, { edge, route: r, slot: 'a', tx: r.x1, bx: r.gx, srcTop: true, dstBottom: false })
    for (let g = r.la + 1; exceeds(r.lb - 1, g); g += 1) put(g, { edge, route: r, fixed: true, tx: r.gx, bx: r.gx })
    put(r.lb - 1, { edge, route: r, slot: 'b', tx: r.gx, bx: r.x2, srcTop: false, dstBottom: true })
  })
  Object.keys(gaps).forEach(function (key) {
    const g = Number(key)
    const top = lineBottom[g]
    const bottom = lineTop[g + 1]
    const near = top + LANE_PAD
    const far = Math.max(near, bottom - ARROW_PX - LANE_PAD)
    function laneY(i, count) {
      const step = exceeds(count, 1) ? Math.min(LANE_STEP, (far - near) / (count - 1)) : 0
      return far - (count - 1 - i) * step
    }
    const order = laneOrder(gaps[g].lanes, gaps[g].fixed, top, bottom, laneY)
    order.forEach(function (piece, i) {
      piece.route.lanes[piece.slot] = laneY(i, order.length)
    })
  })
  const lines = []
  routes.forEach(function (r) {
    const edge = r.edge
    const from = dag.index[edge.from]
    const to = dag.index[edge.to]
    const end = r.yt - ARROW_PX
    let pts
    if (!r.down || (!r.skip && r.lanes.a === undefined)) pts = [[r.x1, r.yf], [r.x2, end]]
    else if (!r.skip) pts = [[r.x1, r.yf], [r.x1, r.lanes.a], [r.x2, r.lanes.a], [r.x2, end]]
    else pts = [[r.x1, r.yf], [r.x1, r.lanes.a], [r.gx, r.lanes.a], [r.gx, r.lanes.b], [r.x2, r.lanes.b], [r.x2, end]]
    const bad = from.state === 'failed' || from.state === 'interrupted'
    const moving = from.state === 'done' && (to.state === 'running' || to.state === 'dispatched')
    const settled = from.state === 'done' && to.state === 'done'
    // An open lane lights its own edges; else a marked set (the path, a model) lights those between its lanes.
    const focus = pick ? edge.from === pick || edge.to === pick : lit ? lit.indexOf(edge.from) !== -1 && lit.indexOf(edge.to) !== -1 : null
    lines.push({
      d: roundedPath(pts, BEND_PX),
      points: pts,
      origin: edge.kind === 'repair' || edge.kind === 'extend',
      // An edge over lanes the reader cut is drawn as implied: dotted and faint, a path rather than one step.
      elided: edge.elided === true,
      tip: `M${r.x2 - 4} ${end} L${r.x2 + 4} ${end} L${r.x2} ${r.yt} Z`,
      tone: bad ? 'error' : moving ? 'accent' : settled ? 'done' : 'wait',
      hollow: !(moving || settled),
      hot: focus === true,
      dim: focus === false
    })
  })
  return { width, height: Math.round(box.height), lines }
}

// The graph as drawn with `folded` layers: each folded layer's lanes stand
// behind one chip (`layer:N`), every edge to or from them drawn to the chip,
// once, and none inside it. A highlight lights a chip that holds a lit lane.
export function foldedView(dag, folded, edges, lit) {
  if (!folded.size) return { index: dag.index, edges, lit }
  const groupOf = function (id) {
    const lane = dag.index[id]
    return lane && folded.has(lane.layer) ? `layer:${lane.layer}` : id
  }
  const index = { ...dag.index }
  folded.forEach(function (at) {
    const summary = layerSummary(dag, at)
    index[`layer:${at}`] = { id: `layer:${at}`, state: summary.state, layer: at, summary }
  })
  const seen = new Set()
  const drawn = []
  edges.forEach(function (edge) {
    const from = groupOf(edge.from)
    const to = groupOf(edge.to)
    const key = `${from}|${to}`
    if (from === to || seen.has(key)) return
    seen.add(key)
    drawn.push({ ...edge, from, to })
  })
  const shownLit = lit
    ? lit.concat(
        Array.from(folded)
          .filter(function (at) {
            return dag.layers[at].some(function (id) {
              return lit.indexOf(id) !== -1
            })
          })
          .map(function (at) {
            return `layer:${at}`
          })
      )
    : lit
  return { index, edges: drawn, lit: shownLit }
}

// A folded layer: one card-wide chip naming the layer, its size and its lanes by state.
function layerTallies(summary) {
  return LAYER_STATE_ORDER.filter(function (word) {
    return own(summary.states, word)
  }).map(function (word) {
    return span(`omh-pane-dv-tally ${toneClass(laneMark(word).tone)}`, `${laneMark(word).glyph} ${summary.states[word]}`, word)
  })
}

function LayerChip({ summary, dim, onLayer }) {
  const counts = layerTallies(summary)
  return withTip(
    t('dgLayerTip'),
    node(
    'button',
    {
      type: 'button',
      className: `omh-pane-dv-card omh-pane-dv-layer${dim ? ' omh-pane-dv-dim' : ''}`,
      'data-lane': `layer:${summary.layer}`,
      'data-tone': segmentTone(`node:${summary.state}`),
      'aria-expanded': false,
      onClick: function () {
        onLayer(summary.layer, true)
      }
    },
    [span('omh-pane-dv-layer-name', `▸ ${t('dgLayerFold', { layer: summary.layer + 1, count: summary.count })}`, 'name'), span('omh-pane-dv-tallies', counts, 'tallies')]
  )
  )
}

function DagCanvas({ dag, pick, lit, reduce, folded, compact, onPick, onLayer }) {
  const [canvas, setCanvas] = useState(null)
  const [drawn, setDrawn] = useState({ width: 0, height: 0, lines: [] })
  // What decides the edges; a poll that changes none of it leaves them be, and a card that grows is the observer's.
  const shown = reduce
    ? dag.edges.filter(function (edge) {
        return dag.implied.indexOf(`${edge.from}.${edge.to}`) === -1
      })
    : dag.edges
  const view = foldedView(dag, folded, shown, lit)
  const shape = [
    pick,
    view.lit ? view.lit.join(',') : '',
    view.edges
      .map(function (edge) {
        return `${edge.from}.${edge.to}`
      })
      .join(','),
    dag.lanes
      .map(function (lane) {
        return `${lane.id}:${lane.state}`
      })
      .join(','),
    Array.from(folded).join(','),
    compact ? 'compact' : ''
  ].join('|')
  useEffect(
    function () {
      if (!canvas) return undefined
      function draw() {
        setDrawn(edgeLines(canvas, { ...dag, edges: view.edges, index: view.index }, pick, view.lit))
      }
      draw()
      const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(draw) : null
      if (observer) observer.observe(canvas)
      return function () {
        if (observer) observer.disconnect()
      }
    },
    [canvas, shape]
  )
  const tagged = exceeds(dag.layers.length, 1)
  return node('div', { className: `omh-pane-dv-canvas${tagged ? ' omh-pane-dv-tagged' : ''}`, ref: setCanvas }, [
    node(
      'svg',
      { className: 'omh-pane-dv-edges', width: drawn.width, height: drawn.height, 'aria-hidden': 'true' },
      drawn.lines.flatMap(function (line, index) {
        const flags = {
          'data-tone': line.tone,
          'data-hollow': line.hollow,
          'data-origin': line.origin,
          'data-elided': line.elided,
          'data-hot': line.hot,
          'data-dim': line.dim
        }
        return [
          node('path', { className: 'omh-pane-dv-edge', d: line.d, ...flags }, [], `e${index}`),
          node('path', { className: 'omh-pane-dv-tip', d: line.tip, ...flags }, [], `a${index}`)
        ]
      }),
      'edges'
    ),
    ...dag.layers.map(function (ids, at) {
      if (folded.has(at)) {
        const group = `layer:${at}`
        return node(
          'div',
          { className: 'omh-pane-dv-row omh-pane-dv-row-folded' },
          jsx(LayerChip, { summary: view.index[group].summary, dim: !!view.lit && view.lit.indexOf(group) === -1, onLayer }, group),
          `row-${at}`
        )
      }
      return node(
        'div',
        { className: 'omh-pane-dv-row' },
        [
          tagged
            ? withTip(
                t('dgLayerTip'),
                node(
                'button',
                {
                  type: 'button',
                  className: 'omh-pane-dv-layer-tag',
                  'aria-expanded': true,
                  onClick: function () {
                    onLayer(at, false)
                  }
                },
                `▾ ${t('dgLayer', { count: at + 1 })}`),
                'tag'
              )
            : null,
          ...ids.map(function (id) {
            return jsx(
              LaneCard,
              { dag, lane: dag.index[id], picked: id === pick, dim: !!lit && lit.indexOf(id) === -1, compact, onPick },
              id
            )
          }),
          // The layer's lanes the reader left out, until the ask for it lands.
          exceeds(layerHidden(dag, at).count, 0) ? span('omh-pane-dv-more', t('graphMore', { count: layerHidden(dag, at).count }), 'more') : null
        ],
        `row-${at}`
      )
    })
  ])
}

// `key` is the chip's place in its row, so two chips that read alike stay two.
function chip(key, text, title, tone) {
  return withTip(title, node('span', { className: `omh-pane-dv-chip${tone ? ` omh-pane-dv-chip-${tone}` : ''}` }, [span('omh-pane-dv-chip-t', text)]), key)
}

// A chip that opens another lane.
function laneLink(dag, id, onPick, label) {
  const lane = dag.index[id]
  return withTip(
    laneTip(dag, lane),
    node(
      'button',
      {
        type: 'button',
        className: 'omh-pane-dv-chip omh-pane-dv-link',
        onClick: function () {
          onPick(id)
        }
      },
      [span('omh-pane-dv-chip-t', label || lane.title)]
    ),
    `${id}-${label || ''}`
  )
}

// The detail's prompt legend: each part's count and its share of the prompt. A count the lane reported reads as
// written, a 0 as 0; a dash only where the lane reported no usage at all, or no prompt to take a share of.
export function usageLegend(usage) {
  const prompt = promptTokens(usage)
  return USAGE_KEYS.map(function (key) {
    const count = usage[key[0]]
    return {
      part: key[1],
      label: t(key[2]),
      count: usage.reported ? tokenCountText(count) : '—',
      share: exceeds(prompt, 0) ? `${((count / prompt) * 100).toFixed(1)}%` : '—'
    }
  })
}

function LaneDetail({ dag, lane, onPick, seat, receivedAt, inspect }) {
  const usage = lane.usage
  const now = Date.now() / 1000
  const when = laneSpan(lane, receivedAt ? receivedAt / 1000 : now, now)
  const facts = [
    [t('dgElapsed'), lane.elapsed === null ? '—' : elapsedText(lane.elapsed)],
    [t('dgStartedAt'), when ? clockText(when.start, true) : '—'],
    [t('dgEndedAt'), when ? (when.open ? t('dgNow') : clockText(when.end, true)) : '—'],
    [t('dgTokens'), tokensText(allTokens(usage))],
    [t('dgCacheHit'), percentText(cacheHit(usage))],
    [t('dgCost'), usage.cost !== null ? costText(usage.cost, usage.estimated, usage.partial) : usage.seen ? t('dgUnpriced') : '—'],
    [t('dgOutput'), exceeds(usage.output, 0) ? `↓${tokensText(usage.output)}` : '—']
  ]
  return node('div', { className: 'omh-pane-dv-detail', ref: seat, 'data-detail': lane.id }, [
    node('div', { className: 'omh-pane-dv-head' }, [
      span(`omh-pane-dv-badge ${toneClass(lane.tone)}`, `${lane.glyph} ${stepWord(lane)}`),
      span('omh-pane-dv-name', lane.title),
      withTip(
        'Esc',
        node(
          'button',
          {
            type: 'button',
            className: 'omh-pane-dv-x',
            onClick: function () {
              onPick('')
            }
          },
          t('dgClose')
        ),
        'close'
      )
    ]),
    inspect ? inspect(lane) : null,
    node('div', { className: 'omh-pane-dv-chips' }, [
      lane.category ? chip('category', lane.category) : null,
      lane.model
        ? chip('model', `${lane.model}${lane.effort ? ` · ${lane.effort}` : ''}`, t('dgModelTip'), 'model')
        : chip('model', t('dgNotStarted'), t('dgNotStartedTip')),
      Number.isInteger(lane.layer) ? chip('layer', t('dgLayer', { count: lane.layer + 1 })) : chip('layer', t('dgOutsideDag')),
      lane.role && lane.role !== 'build' ? chip('role', lane.role) : null,
      lane.origin ? chip('origin', t(lane.origin === 'repair' ? 'dgRepair' : 'dgExtend'), '', 'warn') : null,
      lane.unchecked ? chip('unchecked', t('dagUnchecked', { count: 1 }), '', 'warn') : null,
      lane.session ? chip('session', t('dgSession', { tail: lane.session }), lane.session) : null
    ]),
    lane.summary ? div('omh-pane-dv-text', lane.summary, 'summary') : null,
    node(
      'div',
      { className: 'omh-pane-dv-facts' },
      facts.map(function (fact) {
        return node('div', { className: 'omh-pane-dv-fact' }, [span('omh-pane-dv-fact-l', fact[0]), span('omh-pane-dv-fact-v', fact[1])], fact[0])
      })
    ),
    withTip(t('dgUsageTip'), node('div', { className: 'omh-pane-dv-usage' }, [
      span('omh-pane-dv-usage-ring', jsx(UsageRing, { usage, size: 44 })),
      node(
        'div',
        { className: 'omh-pane-dv-legend' },
        usageLegend(usage).flatMap(function (row) {
          return [
            span('omh-pane-dv-legend-k', [node('i', { className: `omh-pane-dv-swatch omh-pane-dv-${row.part}` }, []), row.label], `${row.part}-k`),
            span('omh-pane-dv-legend-n', row.count, `${row.part}-n`),
            span('omh-pane-dv-legend-p', row.share, `${row.part}-p`)
          ]
        })
      )
    ]), 'usage'),
    jsx(UsageStack, { usage, big: true }),
    lane.parents.length
      ? node('div', { className: 'omh-pane-dv-sec' }, [
          span('omh-pane-dv-sec-l', t('dgDependsOn')),
          node(
            'div',
            { className: 'omh-pane-dv-links' },
            lane.parents.map(function (id) {
              return laneLink(dag, id, onPick)
            })
          )
        ], 'parents')
      : null,
    lane.children.length
      ? node('div', { className: 'omh-pane-dv-sec' }, [
          span('omh-pane-dv-sec-l', t('dgBlocks', { count: lane.blocks })),
          node(
            'div',
            { className: 'omh-pane-dv-links' },
            lane.children.map(function (id) {
              return laneLink(dag, id, onPick)
            })
          )
        ], 'children')
      : null
  ])
}

function DagStats({ dag, mark, onMark, onPick, open, onOpen }) {
  const on = function (kind, value) {
    return !!mark && mark.kind === kind && mark.value === value
  }
  const head = node('div', { className: 'omh-pane-dv-mrow omh-pane-dv-mh' }, [
    span('omh-pane-dv-cell', t('dgByModel'), 'm'),
    span('omh-pane-dv-cell omh-pane-dv-num', t('dgNodes'), 'n'),
    span('omh-pane-dv-cell omh-pane-dv-num', t('dgTokens'), 't'),
    span('omh-pane-dv-cell', t('dgCacheHit'), 'c'),
    span('omh-pane-dv-cell omh-pane-dv-num', t('dgCost'), 'p')
  ])
  const table = dag.models.map(function (entry) {
    const hit = cacheHit(entry.total)
    return withTip({ title: entry.model, note: t('dgModelRowTip') }, node(
      'button',
      {
        type: 'button',
        className: 'omh-pane-dv-mrow',
        'data-on': on('model', entry.model),
        onClick: function () {
          onMark({ kind: 'model', value: entry.model })
        }
      },
      [
        span('omh-pane-dv-cell', [jsx(ModelMark, { model: entry.model }, 'mark'), entry.model], 'm'),
        span('omh-pane-dv-cell omh-pane-dv-num', `${entry.count}`, 'n'),
        span('omh-pane-dv-cell omh-pane-dv-num', tokensText(allTokens(entry.total)), 't'),
        span(
          'omh-pane-dv-mini',
          [
            span('omh-pane-dv-bar', node('i', { style: { width: hit === null ? '0%' : `${hit * 100}%` } }, []), 'bar'),
            span('omh-pane-dv-mini-n', percentText(hit), 'pct')
          ],
          'c'
        ),
        span(
          'omh-pane-dv-cell omh-pane-dv-num',
          entry.total.priced ? sumCostText(entry.total) : entry.total.lanes ? t('dgUnpriced') : '—',
          'p'
        )
      ]
    ), entry.model)
  })
  const path = dag.path.length
    ? node('div', { className: 'omh-pane-dv-path' }, [
        span('omh-pane-dv-path-l', t('dgCriticalPath'), 'label'),
        ...dag.path.flatMap(function (id, index) {
          return [index ? span('omh-pane-dv-arrow', '→', `ar-${index}`) : null, laneLink(dag, id, onPick)]
        }),
        node(
          'button',
          {
            type: 'button',
            className: 'omh-pane-dv-hl',
            onClick: function () {
              onMark({ kind: 'path', value: '' })
            }
          },
          on('path', '') ? t('dgClearHighlight') : t('dgHighlight'),
          'hl'
        )
      ], 'path')
    : null
  const blockers = dag.bottlenecks.length
    ? node('div', { className: 'omh-pane-dv-path' }, [
        span('omh-pane-dv-path-l', t('dgBottlenecks'), 'label'),
        ...dag.bottlenecks.map(function (item) {
          return laneLink(dag, item.id, onPick, t('dgBlocksTitle', { title: dag.index[item.id].title, count: item.blocks }))
        })
      ], 'blockers')
    : null
  return node(
    'details',
    {
      className: 'omh-pane-dv-stats',
      open,
      onToggle: function (event) {
        onOpen(event.currentTarget.open)
      }
    },
    [
      node('summary', { className: 'omh-pane-dv-stats-h' }, [withTip(t('dgNote'), span('', `${t('dgStats')} ⓘ`), 'label'), span('omh-pane-dv-stats-c', t('dgModels', { count: dag.models.length }), 'count')], 'head'),
      node('div', { className: 'omh-pane-dv-stats-body' }, [dag.models.length ? head : null, ...table, path, blockers], 'body')
    ]
  )
}

// When each lane ran, on the wall clock: a lane's start is its end less its elapsed time, a running lane's is the
// read less what the reader had counted, and its end is now. Null for a lane with no place on the clock: no time yet
// (dispatched, no news), a finished lane the reader sent no end for, or a parked or stuck lane, whose elapsed time
// counts its wait, not its run.
// ponytail: a running lane's start is measured from when the pane received the read, not when the reader took it, so
// it can sit a poll late; a `started_at` on each node would make it exact.
export function laneSpan(lane, readAt, now) {
  if (lane.elapsed === null) return null
  if (lane.ended !== null) return { start: lane.ended - lane.elapsed, end: lane.ended, open: false }
  if (lane.state !== 'running') return null
  const start = readAt - lane.elapsed
  return { start, end: Math.max(start, now), open: true }
}

// How long a lane sat after the last of its parents ended before it started: the scheduler's share of the run. Null
// unless every parent has a closed span: a parent with no clock, or still running, may have ended after the timed
// ones, so no wait can be told. A parent the cut graph hid is not in `lane.parents` at all, so the caller asks only
// where the graph is whole.
export function upstreamGap(lane, spans) {
  const own = spans[lane.id]
  const parents = lane.parents.map(function (id) {
    return spans[id]
  })
  const unknown = parents.some(function (span) {
    return !span || span.open
  })
  if (!own || !parents.length || unknown) return null
  const ready = Math.max.apply(
    null,
    parents.map(function (span) {
      return span.end
    })
  )
  return exceeds(own.start - ready, 1) ? { from: ready, seconds: own.start - ready } : null
}

// The time no lane of the run ran, between its first start and its last end: what the run spent waiting on itself.
function idleSeconds(spans) {
  const sorted = spans.slice().sort(function (a, b) {
    return a.start - b.start
  })
  let idle = 0
  let reach = sorted.length ? sorted[0].end : 0
  sorted.forEach(function (when) {
    if (exceeds(when.start, reach)) idle += when.start - reach
    reach = Math.max(reach, when.end)
  })
  return idle
}

// Drawn last where lanes share a line, so they stay on top: what runs, then a wait, then a failure.
const TL_ON_TOP = ['accent', 'warn', 'error']
// The folded strip's bands, by how many of the run's lanes ran at once: one, a few, many. Shades of the running
// accent, lightest for one, so the strip never borrows done green, waiting yellow or failed red for a count.
const TL_BANDS = [
  { most: 1, tone: 'tl-one' },
  { most: 5, tone: 'tl-few' },
  { most: Infinity, tone: 'tl-many' }
]
const TL_TIP_LANES = 6
// States in which a lane has not run yet, so an untimed one leaves no gap unexplained.
const NOT_RUN = ['waiting', 'planned', 'pending', 'ready']

// The run cut wherever the count of its lanes running changes, each piece banded by that count and merged into the
// piece before it when the band is the same; a piece no lane ran in is idle, band -1.
function concurrencyPieces(items) {
  const cuts = Array.from(
    new Set(
      [].concat.apply(
        [],
        items.map(function (item) {
          return [item.when.start, item.when.end]
        })
      )
    )
  ).sort(function (a, b) {
    return a - b
  })
  const pieces = []
  cuts.slice(1).forEach(function (to, index) {
    const from = cuts[index]
    const active = items.filter(function (item) {
      return reaches(from, item.when.start) && exceeds(item.when.end, from)
    })
    const count = active.length
    const band = count
      ? TL_BANDS.findIndex(function (entry) {
          return reaches(entry.most, count)
        })
      : -1
    const last = pieces[pieces.length - 1]
    if (last && last.band === band) {
      last.end = to
      last.low = Math.min(last.low, count)
      last.high = Math.max(last.high, count)
      active.forEach(function (item) {
        if (!last.items.includes(item)) last.items.push(item)
      })
    } else pieces.push({ start: from, end: to, band, low: count, high: count, items: active.slice() })
  })
  return pieces
}

// The run on one time axis. Folded, one strip in the head beside the run's span and idle time, coloured by how many
// lanes ran at once, each piece's lanes a hover away. Open, a line a lane under its layer, named, with its own time,
// a click opening it. Hover cards carry the rest: a lane's model, clocks and wait, the run's layers and peak.
function DagTimeline({ dag, receivedAt, pick, onPick, open, onOpen }) {
  const live = dag.all.some(function (lane) {
    return lane.state === 'running' && lane.ended === null && lane.elapsed !== null
  })
  const now = useClock(live) / 1000
  const readAt = receivedAt ? receivedAt / 1000 : now
  const spans = {}
  dag.all.forEach(function (lane) {
    spans[lane.id] = laneSpan(lane, readAt, now)
  })
  const timed = Object.values(spans).filter(Boolean)
  if (!timed.length) return null
  const edge = function (list, pickEnd) {
    return Math[pickEnd ? 'max' : 'min'].apply(
      null,
      list.map(function (when) {
        return pickEnd ? when.end : when.start
      })
    )
  }
  // The stretch a list of spans covers, open while any of them runs.
  const reach = function (list) {
    return list.length
      ? {
          start: edge(list, false),
          end: edge(list, true),
          open: list.some(function (when) {
            return when.open
          })
        }
      : null
  }
  const first = edge(timed, false)
  const last = edge(timed, true)
  // Only a scale: a span of no length still needs a width to draw on.
  const width = Math.max(1, last - first)
  const withDay = new Date(first * 1000).toDateString() !== new Date((first + width) * 1000).toDateString()
  const scaleOf = function (from, size) {
    return {
      at: function (seconds) {
        return `${(((seconds - from) / size) * 100).toFixed(2)}%`
      },
      length: function (seconds) {
        return `${((seconds / size) * 100).toFixed(2)}%`
      }
    }
  }
  const full = scaleOf(first, width)
  const range = function (when) {
    return `${clockText(when.start, withDay)}–${when.open ? t('dgNow') : clockText(when.end, withDay)}`
  }
  const run = dag.lanes
    .map(function (lane) {
      return spans[lane.id]
    })
    .filter(Boolean)
  const runReach = reach(run)
  const runWidth = runReach ? runReach.end - runReach.start : 0
  const idle = idleSeconds(run)
  // A gap is the run's idle time only where the graph shows every lane and every lane that ran is timed; otherwise it
  // is only time no drawn lane ran.
  const whole = !dag.hidden && dag.lanes.every(function (lane) {
    return spans[lane.id] || NOT_RUN.includes(lane.state)
  })
  const groups = dag.layers
    .map(function (ids, layer) {
      const lanes = ids
        .map(function (id) {
          return dag.index[id]
        })
        .filter(Boolean)
      return { key: `layer-${layer}`, label: t('dgLayerShort', { count: layer + 1 }), name: t('dgLayer', { count: layer + 1 }), lanes }
    })
    .concat(dag.outside.length ? [{ key: 'outside', label: t('dgOutsideShort'), name: t('dgOutsideDag'), lanes: dag.outside }] : [])
    .map(function (group) {
      const items = group.lanes.map(function (lane) {
        const when = spans[lane.id]
        // Not in a cut graph: it has already dropped the edges to its hidden lanes, so a parent may be missing.
        return { lane, when, group: group.label, gap: when && !lane.outside && !dag.hidden ? upstreamGap(lane, spans) : null }
      })
      const started = items
        .filter(function (item) {
          return item.when
        })
        .map(function (item) {
          return item.when
        })
      const pending = items.length - started.length
      const covered = reach(started)
      return { ...group, items, reach: covered, figure: covered ? elapsedText(covered.end - covered.start) : pending ? `○ ${pending}` : '—' }
    })
  const marks = function (items, place) {
    const drawn = items.filter(function (item) {
      return item.when
    })
    const waits = drawn
      .filter(function (item) {
        return item.gap
      })
      .map(function (item) {
        return node('span', { className: 'omh-pane-dv-tl-wait', style: { left: place.at(item.gap.from), width: place.length(item.gap.seconds) } }, [], `wait-${item.lane.id}`)
      })
    const bars = drawn
      .slice()
      .sort(function (a, b) {
        return TL_ON_TOP.indexOf(a.lane.tone) - TL_ON_TOP.indexOf(b.lane.tone)
      })
      .map(function (item) {
        return node(
          'span',
          { className: `omh-pane-dv-tl-bar ${toneClass(item.lane.tone)}`, 'data-open': item.when.open ? 'true' : 'false', style: { left: place.at(item.when.start), width: place.length(item.when.end - item.when.start) } },
          [],
          `bar-${item.lane.id}`
        )
      })
    return waits.concat(bars)
  }
  const runItems = [].concat.apply(
    [],
    groups
      .filter(function (group) {
        return group.key !== 'outside'
      })
      .map(function (group) {
        return group.items.filter(function (item) {
          return item.when
        })
      })
  )
  const pieces = concurrencyPieces(runItems)
  const peak = pieces.reduce(function (most, piece) {
    return Math.max(most, piece.high)
  }, 0)
  const runScale = runReach ? scaleOf(runReach.start, Math.max(1, runWidth)) : full
  const runFigure = runReach ? elapsedText(runWidth) : '—'
  const laneLine = function (item) {
    return div(
      'omh-pane-tip-li',
      [span(`omh-pane-tip-mark ${toneClass(item.lane.tone)}`, item.lane.glyph, 'glyph'), span('omh-pane-tip-name', item.lane.title, 'name'), span('omh-pane-tip-aside omh-pane-mono', item.group, 'layer')],
      item.lane.id
    )
  }
  const pieceCard = function (piece) {
    if (piece.band === -1) return { mark: '○', tone: 'muted', title: t(whole ? 'dgIdleLabel' : 'dgGapLabel'), aside: elapsedText(piece.end - piece.start), meta: range(piece) }
    const lanes = piece.items.slice().sort(function (a, b) {
      return a.when.start - b.when.start
    })
    const more = lanes.length - TL_TIP_LANES
    return {
      mark: '■',
      tone: TL_BANDS[piece.band].tone,
      title: piece.low === piece.high ? t('dgAtOnce', { count: piece.high }) : t('dgAtOnceRange', { low: piece.low, high: piece.high }),
      aside: elapsedText(piece.end - piece.start),
      meta: range({
        start: piece.start,
        end: piece.end,
        open: piece.items.some(function (item) {
          return item.when.open && item.when.end === piece.end
        })
      }),
      body: div('omh-pane-tip-list', lanes.slice(0, TL_TIP_LANES).map(laneLine).concat(exceeds(more, 0) ? [div('omh-pane-tip-more', t('dgMoreLanes', { count: more }), 'more')] : []), 'list')
    }
  }
  const strip = node(
    'span',
    { className: 'omh-pane-dv-tl-strip' },
    pieces.map(function (piece, index) {
      return withTip(
        pieceCard(piece),
        node('span', { className: `omh-pane-dv-tl-seg ${piece.band === -1 ? 'omh-pane-dv-tl-idle' : toneClass(TL_BANDS[piece.band].tone)}`, style: { left: runScale.at(piece.start), width: runScale.length(piece.end - piece.start) } }),
        `seg-${index}`
      )
    }),
    'strip'
  )
  const legend = div(
    'omh-pane-tip-legend',
    [span('', t('dgAtOnceLegend'), 'label')].concat(
      TL_BANDS.map(function (entry, index) {
        const low = index ? TL_BANDS[index - 1].most + 1 : 1
        const words = entry.most === Infinity ? `${low}+` : entry.most === low ? `${low}` : `${low}–${entry.most}`
        return span('omh-pane-tip-key', [span(`omh-pane-tip-swatch ${toneClass(entry.tone)}`, '', 'swatch'), words], `band-${index}`)
      })
    ),
    'legend'
  )
  const layerChart = div(
    'omh-pane-tip-layers',
    groups.map(function (group) {
      const count = function (tone) {
        return group.items.filter(function (item) {
          return item.lane.tone === tone
        }).length
      }
      const failed = count('error')
      const running = count('accent')
      return div(
        'omh-pane-tip-layer',
        [
          span('omh-pane-tip-k', group.label, 'label'),
          span('omh-pane-tip-track', group.reach ? node('span', { className: 'omh-pane-tip-bar', style: { left: full.at(group.reach.start), width: full.length(group.reach.end - group.reach.start) } }) : [], 'track'),
          span('omh-pane-tip-v omh-pane-mono', [group.figure, failed ? span('omh-pane-error', ` ▲${failed}`, 'failed') : null, running ? span('omh-pane-accent', ` ●${running}`, 'running') : null], 'figure')
        ],
        group.key
      )
    }),
    'layers'
  )
  const overview = {
    title: t('dgTimeline'),
    aside: runFigure,
    meta: runReach ? range(runReach) : null,
    rows: [
      exceeds(idle, 1) ? (whole ? [t('dgIdleLabel'), `${elapsedText(idle)} · ${Math.round((idle / Math.max(1, runWidth)) * 100)}%`] : [t('dgGapLabel'), elapsedText(idle)]) : null,
      peak ? [t('dgPeakLabel'), t('dgAtOnce', { count: peak })] : null
    ],
    body: div('omh-pane-tip-stack', [runReach ? legend : null, layerChart, whole ? null : div('omh-pane-tip-note', t('dgPartialTip'), 'partial')], 'body')
  }
  const laneCard = function (item) {
    return laneTip(dag, item.lane, { when: item.when, gap: item.gap, withDay, track: item.when ? span('omh-pane-tip-track', marks([item], full), 'where') : null })
  }
  const laneRow = function (group) {
    return function (item, index) {
      const lane = item.lane
      const when = item.when
      return withTip(
        laneCard(item),
        node(
          'button',
          {
            type: 'button',
            className: 'omh-pane-dv-tl-lane',
            'data-lane': lane.id,
            'aria-pressed': lane.id === pick,
            onClick: function () {
              onPick(lane.id === pick ? '' : lane.id)
            }
          },
          [
            span('omh-pane-dv-tl-label', index ? '' : group.label, 'label'),
            span(`omh-pane-dv-tl-glyph ${toneClass(lane.tone)}`, lane.glyph, 'glyph'),
            span('omh-pane-dv-tl-name', lane.title, 'name'),
            span('omh-pane-dv-tl-track', marks([item], full), 'track'),
            span('omh-pane-dv-tl-fig omh-pane-mono', when ? elapsedText(when.end - when.start) : '—', 'figure')
          ]
        ),
        lane.id
      )
    }
  }
  return node(
    'details',
    {
      className: 'omh-pane-dv-stats omh-pane-dv-tl',
      open,
      onToggle: function (event) {
        onOpen(event.currentTarget.open)
      }
    },
    [
      node('summary', { className: 'omh-pane-dv-stats-h' }, [span('', t('dgTimeline'), 'label'), open || !runReach ? null : strip, withTip(overview, span('omh-pane-dv-stats-c omh-pane-mono', runFigure), 'count')], 'head'),
      open
        ? node(
            'div',
            { className: 'omh-pane-dv-tl-body' },
            [
              ...groups.map(function (group) {
                return div('omh-pane-dv-tl-group', group.items.map(laneRow(group)), group.key)
              }),
              div(
                'omh-pane-dv-tl-axis omh-pane-mono',
                node('span', { className: 'omh-pane-dv-tl-ticks' }, [span('', clockText(first, withDay), 'start'), span('', live ? t('dgNow') : clockText(last, withDay), 'end')], 'ticks'),
                'axis'
              )
            ],
            'body'
          )
        : null
    ]
  )
}

// The DAG view's settings, as stored or as the defaults: fold finished and
// far-off layers of a large run, show the figures and the stats, leave implied edges out, full cards.
// In the redesigned shell the figures and the stats start off: the usage section and the DAG page hold them, and
// the View menu turns them on.
export function dagViewOptions(stored, redesigned) {
  const value = stored && typeof stored === 'object' ? stored : {}
  const quiet = redesigned === true
  return {
    fold: FOLD_MODES.indexOf(value.fold) === -1 ? 'auto' : value.fold,
    figures: quiet ? value.figures === true : value.figures !== false,
    stats: quiet ? value.stats === true : value.stats !== false,
    implied: value.implied === true,
    compact: quiet ? value.compact !== false : value.compact === true
  }
}

const FOLD_WORDS = { auto: 'dgFoldAuto', active: 'dgFoldActive', open: 'dgFoldOpen', closed: 'dgFoldClosed' }

// The fold modes as buttons in the graph's heading, one press away; pressing one, even the one in force, drops the
// layers folded or opened by hand.
function DagFoldBar({ fold, onFold }) {
  return node(
    'div',
    { className: 'omh-pane-seg omh-pane-dv-modes', role: 'group', 'aria-label': t('dgFoldMode') },
    FOLD_MODES.map(function (mode) {
      return withTip(
        t(`${FOLD_WORDS[mode]}Tip`),
        node(
          'button',
          {
            type: 'button',
            className: 'omh-pane-seg-b',
            'aria-pressed': fold === mode,
            onClick: function () {
              onFold(mode)
            }
          },
          t(FOLD_WORDS[mode])
        ),
        mode
      )
    }),
    'bar'
  )
}
const SHOW_WORDS = [
  ['figures', 'dgShowFigures'],
  ['stats', 'dgShowStats'],
  ['implied', 'dgShowImplied'],
  ['compact', 'dgShowCompact']
]

// Closes a menu on a press outside `root`.
function useOutsidePress(open, root, close) {
  useEffect(
    function () {
      if (!open || typeof document === 'undefined') return undefined
      const away = function (event) {
        if (root && !root.contains(event.target)) close()
      }
      document.addEventListener('mousedown', away)
      return function () {
        document.removeEventListener('mousedown', away)
      }
    },
    [open, root]
  )
}

// The DAG view's options: how layers fold, and what the view shows.
function DagOptions({ options, onChange }) {
  const [open, setOpen] = useState(false)
  const [root, setRoot] = useState(null)
  useOutsidePress(open, root, function () {
    setOpen(false)
  })
  const option = function (key, label, on, role, onPick) {
    return node(
      'button',
      { type: 'button', role, className: 'omh-pane-pick-opt', 'aria-checked': on, 'data-on': on, onClick: onPick },
      [span('omh-pane-opt-mark', on ? '✓' : '', 'mark'), span('', label, 'label')],
      key
    )
  }
  return node(
    'span',
    {
      className: 'omh-pane-pick',
      ref: setRoot,
      onKeyDown: function (event) {
        if (event.key === 'Escape') setOpen(false)
      }
    },
    [
      node(
        'button',
        {
          type: 'button',
          className: 'omh-pane-dag-pick',
          'aria-label': t('dgViewLabel'),
          'aria-haspopup': 'menu',
          'aria-expanded': open,
          onClick: function () {
            setOpen(!open)
          }
        },
        t('dgView'),
        'button'
      ),
      open
        ? node(
            'div',
            { className: 'omh-pane-pick-menu', role: 'menu', 'aria-label': t('dgViewLabel') },
            [
              span('omh-pane-menu-label', t('dgShowLabel'), 'show-label'),
              ...SHOW_WORDS.map(function (entry) {
                return option(`show-${entry[0]}`, t(entry[1]), options[entry[0]], 'menuitemcheckbox', function () {
                  onChange({ [entry[0]]: !options[entry[0]] })
                })
              })
            ],
            'menu'
          )
        : null
    ]
  )
}

// `onPicked` hands the open lane to the caller: the DAG page holds it (`picked`) and draws its own detail beside the
// graph, so the view draws none; the pane's view holds the lane itself and draws the detail under the cards.
// A narrow pane can review the same nodes in topological order without a canvas. There is
// only one selection across the two views; no second poll, copy of the graph or stored layout.
function StepRows({ dag, pick, onPick }) {
  return div('omh-pane-step-list', dag.layers.flat().map(function (id) {
    const lane = dag.index[id]
    const word = stepWord(lane)
    return node('button', {
      type: 'button',
      className: 'omh-pane-step',
      'data-step': id,
      'aria-pressed': id === pick,
      onClick: function () { onPick(id === pick ? '' : id) }
    }, [
      span(`omh-pane-step-mark ${toneClass(lane.tone)}`, lane.glyph, 'icon'),
      span('omh-pane-step-name', lane.title, 'name'),
      span(`omh-pane-step-word ${toneClass(lane.tone)}`, word, 'state')
    ], id)
  }))
}

function DagView({ dag, summary, options, onOptions, onOpen, receivedAt, picked, onPicked, inspect }) {
  const [list, setList] = useState(false)
  const [ownPick, setOwnPick] = useState('')
  const held = typeof onPicked === 'function'
  const pick = held ? picked || '' : ownPick
  const setPick = held ? onPicked : setOwnPick
  const [mark, setMark] = useState(null)
  const [statsOpen, setStatsOpen] = useState(true)
  const [timelineOpen, setTimelineOpen] = useState(false)
  // The layers the person folded or opened by hand, for this run under this mode; a new mode starts over.
  const [overrides, setOverrides] = useState({ key: '', layers: {} })
  const [seat, setSeat] = useState(null)
  // A lane opened below the cards is scrolled into reach once, when it opens.
  useEffect(
    function () {
      if (seat && typeof seat.scrollIntoView === 'function') seat.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    },
    [pick, seat]
  )
  const runKey = `${dag.name}|${options.fold}`
  const layers = overrides.key === runKey ? overrides.layers : {}
  const folded = foldedLayers(dag, options.fold, layers, pick)
  // Where the reader cut the graph, the layers drawn open are asked for whole; asking for all of them, not only those
  // still short, keeps the ask the same once they arrive.
  const ask = dag.hiddenAt
    ? dag.layers
        .map(function (ids, at) {
          return at
        })
        .filter(function (at) {
          return !folded.has(at)
        })
        .join(',')
    : ''
  useEffect(
    function () {
      if (onOpen) onOpen(ask)
    },
    [ask]
  )
  // Gone, or replaced by another run's view: its layers are not the next graph's, which may be small.
  useEffect(function () {
    return function () {
      if (onOpen) onOpen('')
    }
  }, [])
  const onLayer = function (at, open) {
    setOverrides({ key: runKey, layers: { ...layers, [String(at)]: open } })
  }
  const onFold = function (mode) {
    setOverrides({ key: '', layers: {} })
    if (mode !== options.fold) onOptions({ fold: mode })
  }
  const lane = dag.index[pick] || null
  const toggle = function (next) {
    setMark(function (now) {
      return now && now.kind === next.kind && now.value === next.value ? null : next
    })
  }
  return node(
    'div',
    {
      className: 'omh-pane-dv',
      onKeyDown: function (event) {
        if (event.key === 'Escape') setPick('')
      }
    },
    [
      // Four levels, each drawn its own way (owner, 2026-11-22): the section; the run's head card, its name and
      // figures; its blocks (stats, timeline, graph, outside lanes) under one kind of heading, each body on a rail;
      // the layers and cards inside the graph.
      summary || options.figures ? div('omh-pane-dv-runhead', [div('omh-pane-run', summary, 'run'), options.figures ? jsx(DagFigures, { dag }, 'figures') : null], 'head') : null,
      options.stats ? jsx(DagStats, { dag, mark, onMark: toggle, onPick: setPick, open: statsOpen, onOpen: setStatsOpen }, 'stats') : null,
      jsx(DagTimeline, { dag, receivedAt, pick, onPick: setPick, open: timelineOpen, onOpen: setTimelineOpen }, 'timeline'),
      div('omh-pane-dv-graph', [
        // The fold modes sit in the graph's heading: they fold its layers and nothing else.
        div('omh-pane-viewbar', [
          node('div', { className: 'omh-pane-views', role: 'group', 'aria-label': t('dgViewLabel') },
            ['dgGraph', 'rrList'].map(function (key) {
              return node('button', {
                type: 'button', 'aria-pressed': list === (key === 'rrList'),
                onClick: function () { setList(key === 'rrList') }
              }, t(key), key)
            }), 'views'),
          list ? null : jsx(DagFoldBar, { fold: options.fold, onFold }, 'fold')
        ], 'head'),
        list ? div('omh-pane-step-wrap', [
          jsx(StepRows, { dag, pick, onPick: setPick }, 'list'),
          exceeds(dag.hidden, 0) ? div('omh-pane-more', t('graphMore', { count: dag.hidden }), 'hidden') : null
        ], 'steps') : div('omh-pane-dv-graph-body', [
          jsx(DagCanvas, { dag, pick, lit: markedLanes(dag, mark), reduce: !options.implied, folded, compact: options.compact, onPick: setPick, onLayer }, 'canvas'),
          exceeds(dag.hidden, 0) ? div('omh-pane-more', t('graphMore', { count: dag.hidden }), 'hidden') : null
        ], 'body')
      ], 'graph'),
      // The lanes no node of the run owns, the way the TUI's `outside DAG` group draws them: after the run, out of its
      // layers and edges, one row a lane.
      dag.outside.length
        ? div('omh-pane-dv-outside', [
            div('omh-pane-dv-stats-h omh-pane-dv-sub', [span('', t('dgOutsideDag'), 'label'), span('omh-pane-dv-stats-c omh-pane-mono', `${dag.outside.length}`, 'count')], 'head'),
            div('omh-pane-dv-outside-body', dag.outside.map(function (lane) {
              return jsx(OutsideRow, { dag, lane, picked: lane.id === pick, onPick: setPick }, lane.id)
            }), 'body')
          ], 'outside')
        : null,
      lane && !held ? jsx(LaneDetail, { dag, lane, onPick: setPick, seat: setSeat, receivedAt, inspect }, 'detail') : null
    ]
  )
}

// The session's dag runs in a menu; the newest is what the pane follows, so choosing it clears the pick.
// The menu is drawn in the pane's own tokens: the native one a select opens takes its colours from the system, not the theme.
function DagRunPicker({ choices, onPick }) {
  const [open, setOpen] = useState(false)
  const [root, setRoot] = useState(null)
  useOutsidePress(open, root, function () {
    setOpen(false)
  })
  const current =
    choices.options.find(function (option) {
      return option.run === choices.current
    }) || choices.options[0]
  // Arrow keys walk the options; Escape closes and gives the focus back to the button.
  const walk = function (event) {
    if (event.key === 'Escape' && open) {
      setOpen(false)
      if (root) root.querySelector('button').focus()
    } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && root) {
      event.preventDefault()
      if (!open) return setOpen(true)
      const items = Array.from(root.querySelectorAll('[role=option]'))
      const at = items.indexOf(document.activeElement)
      const next = event.key === 'ArrowDown' ? at + 1 : at - 1
      const target = items[Math.min(items.length - 1, Math.max(0, next))]
      if (target) target.focus()
    }
  }
  return node(
    'span',
    { className: 'omh-pane-pick', ref: setRoot, onKeyDown: walk },
    [
      node(
        'button',
        {
          type: 'button',
          className: 'omh-pane-dag-pick',
          'aria-label': t('dagPickLabel'),
          'aria-haspopup': 'listbox',
          'aria-expanded': open,
          onClick: function () {
            setOpen(!open)
          }
        },
        current ? current.label : '',
        'button'
      ),
      open
        ? node(
            'div',
            { className: 'omh-pane-pick-menu', role: 'listbox', 'aria-label': t('dagPickLabel') },
            choices.options.map(function (option) {
              const on = option.run === choices.current
              return node(
                'button',
                {
                  type: 'button',
                  role: 'option',
                  className: 'omh-pane-pick-opt',
                  'aria-selected': on,
                  'data-on': on,
                  onClick: function () {
                    setOpen(false)
                    onPick(option.run === choices.newest ? '' : option.run)
                  }
                },
                option.label,
                option.run
              )
            }),
            'menu'
          )
        : null
    ]
  )
}

// The DAG view's options as the pane and the page both hold them: read from the app's local storage once, written
// back on every change.
// Where the View menu's choices are kept. Each shell has its own: they start from different defaults and a stored
// choice holds every switch, so one store would carry a shell's defaults into the other as if they were chosen.
export function dagViewStore(redesigned) {
  return redesigned ? `${DAG_VIEW_STORE}-portal` : DAG_VIEW_STORE
}

function useDagOptions() {
  const [options, setOptionsState] = useState(function () {
    return dagViewOptions(readStore(dagViewStore(redesignedShell())), redesignedShell())
  })
  return [
    options,
    function (next) {
      const merged = dagViewOptions({ ...options, ...next }, redesignedShell())
      setOptionsState(merged)
      writeStore(dagViewStore(redesignedShell()), merged)
    }
  ]
}

// The one DAG block. Whatever the graph -- a dag-ulw run, running or settled,
// a fanout, the native delegation tree, the runtime graph -- it is the same
// view: the run's line, then its cards, folded by layer as the view options
// say. With no graph it says so, and still offers the session's earlier runs.
// Use only the drawn run's own identities. A native team, a child outside the graph or
// an older host without an owner must not acquire an unrelated DAG inspector link.
export function hudReview(graph, dag) {
  if (!dag || !graph || !graph.dag_run || graph.ledger_pruned) return null
  const state = safeText(graph.dag_state)
  if (['cancelled', 'paused', 'unavailable'].includes(state)) return { text: stateWord(state), tone: 'muted' }
  const lane = dag.lanes.find(function (item) { return item.state === 'failed' }) ||
    dag.lanes.find(function (item) { return item.status === 'parked' }) ||
    dag.lanes.find(function (item) { return item.state === 'running' })
  if (!lane) {
    const verdict = safeText(graph.dag_verdict)
    if (state === 'done' && (verdict === 'unverified' || verdict === 'inconclusive')) return { text: t('rvUnverified'), tone: 'warn' }
    return own(VERDICT_TONES, verdict)
      ? { text: enumWord('pgVerdict', verdict), tone: VERDICT_TONES[verdict] } : null
  }
  const waiting = lane.children.filter(function (id) {
    const child = dag.index[id]
    return child.status === 'held' || (child.state === 'waiting' && !['ready', 'parked'].includes(child.status))
  })
  let text = t('rrNode', { step: lane.title, state: stepWord(lane) })
  if (lane.status === 'parked') text = t('rrHold', { name: lane.title })
  else if (lane.state === 'failed' && !dag.hidden && waiting.length) text = t('rrRelated', { name: text, count: waiting.length })
  return { text, tone: lane.tone, lane }
}

function DagSection({ payload, state, session, picked, onPick, onOpen, receivedAt }) {
  const named = !!session
  const [options, setOptions] = useDagOptions()
  const choices = payload ? dagRunChoices(payload, picked) : null
  const graph = payload ? sectionGraph(payload, named) : null
  // The run drawn: the one picked, else the newest the reader lists; a run that replaces it is a new view.
  const run = picked || safeText((rows(payload && payload.dag_runs)[0] || {}).run)
  const view = graph ? delegationView({ delegation_graph: graph }) : null
  const dag = view ? dagModel(graph) : null
  const review = hudReview(graph, dag)
  const owner = safeText(graph && graph.owner_session_id) || session || ''
  const drawnRun = safeText(graph && graph.dag_run)
  const inspect = function (lane, label) {
    const record = pageReachable && owner && drawnRun && lane && rows(graph.nodes).find(function (item) {
      return item.id === lane.id && !item.outside_dag && item.dag_node
    })
    if (!record) return label ? div('omh-pane-brief', label, 'brief') : null
    return node('button', {
      type: 'button', className: label ? 'omh-pane-brief' : 'omh-pane-inspect',
      'aria-label': t('rrExpand') + ' · ' + (review && label ? review.text : lane.title),
      onClick: function () { openDagPage({ session: owner, run: drawnRun, node: safeText(record.dag_node) }) }
    }, [label || t('rrInspect'), span('omh-pane-jump', '↗', 'open')], 'inspect')
  }
  const controls = [
    choices ? jsx(DagRunPicker, { choices, onPick }, 'pick') : null,
    dag ? jsx(DagOptions, { options, onChange: setOptions }, 'options') : null,
    // The same run with a page's room, where the host has one to open.
    pageReachable
      ? withTip(
          t('pgOpenPage'),
          node(
            'button',
            {
              type: 'button',
              className: 'omh-pane-dag-open',
              'aria-label': t('pgOpenPage'),
              onClick: function () {
                openDagPage({ session: owner, run: drawnRun || run })
              }
            },
            '↗'
          ),
          'page'
        )
      : null
  ].filter(Boolean)
  return jsx(Section, {
    id: 'dag',
    label: t('sectionDag'),
    lead: review ? inspect(review.lane, span(toneClass(review.tone), review.text, 'label')) : null,
    count: view ? `${view.done}/${view.total}` : '',
    countClass: 'omh-pane-mono',
    control: controls.length ? node('span', { className: 'omh-pane-controls' }, controls) : null,
    state,
    empty: dag || (view && view.note) ? null : { title: t('dagEmptyTitle'), description: choices ? t('dagEmptyRuns') : t('dagEmptyDescription') },
    children: dag
      ? [jsx(DagView, { dag, summary: view.summary, options, onOptions: setOptions, onOpen, receivedAt, inspect }, `dag-${run}|${dag.name}`)]
      : view && view.note
        ? [div('omh-pane-run', view.summary, 'run'), div('omh-pane-more', view.note, 'counts')]
        : null
  })
}

const ROUTE_TONE = { route: 'tertiary', 'route-fallback': 'warn', maestro: 'tertiary', kanban: 'tertiary' }

// A subagent Hermes started itself (`native`) is also the host's to show: while it runs, the composer lists it with
// its goal, a ticking clock, its transcript and its controls. Its row here leads with what the host does not say:
// the route it went out on, in full (it wraps, where every other row cuts it), and its tokens where a second clock
// would tick beside the host's (its time, where Hermes has counted no token for it yet). A finished one has left the
// composer's list, so its row keeps its time. The hover card has every figure either way.
function RouteRow({ row, extraSeconds, native, chat }) {
  const id = (safeText(row.task_id) || safeText(row.role)).slice(0, 8)
  const title = longText(row.action) || id || t('untitled')
  const route = routeIdentity(row)
  const figures = rowFigures(row, extraSeconds)
  const mark = rowMark(row)
  // The row keeps what tells rows apart; its card has the whole title, the full route and every figure.
  const card = {
    mark: mark.glyph || '●',
    tone: mark.tone,
    title,
    aside: figures.elapsed,
    meta: [id, route.text].filter(Boolean).join(' · '),
    rows: [figures.state ? [t('tipState'), figures.state, figures.stateTone] : null],
    body: [figures.tokens, figures.cost].concat(figures.extras).filter(Boolean).length
      ? div(
          'omh-pane-tip-list',
          [figures.tokens, figures.cost].concat(figures.extras).filter(Boolean).map(function (extra, index) {
            return div('omh-pane-tip-line', extra, `x${index}`)
          }),
          'extras'
        )
      : null
  }
  return withTip(
    card,
    node('div', { className: 'omh-agent', 'data-lane': route.kind, 'data-native': native ? 'true' : undefined }, [
      span(`omh-agent-glyph ${toneClass(mark.tone)}`, mark.spinning ? jsx(GlyphSpinner, { spinner: 'braille', ariaLabel: t('spinnerLabel') }) : mark.glyph),
      span('omh-agent-title', collapsePaths(title)),
      span('omh-agent-id omh-agent-key omh-pane-mono', id),
      node('div', { className: 'omh-agent-sub' }, [
        span(`omh-agent-route omh-pane-mono ${toneClass(ROUTE_TONE[route.kind])}`, [jsx(ModelMark, { model: row.model }, 'mark'), route.text]),
        span(`omh-agent-state ${toneClass(figures.stateTone)}`, figures.state),
        span('omh-agent-figure omh-pane-mono', (native && isRunningRow(row) && figures.tokens) || figures.elapsed)
      ]),
      chat ? span('omh-agent-chat', chat, 'chat') : null
    ])
  )
}

const AGENT_ROWS = 6

// The chat an every-chat row works for, in words: this one, the title Hermes gave the delegating chat, or `another
// chat` where the reader names none (an older backend). A row is this chat's when this chat's own read lists it, the
// drawn run binds it, or it names this chat as its parent.
export function agentChatLabel(row, own, sessionId) {
  const tail = safeText(row.task_id)
  if ((tail && own.has(tail)) || (sessionId && safeText(row.parent_session) === sessionId)) return t('agentsInThisChat')
  const title = safeText(row.parent_title)
  return title ? t('agentsInChat', { chat: title }) : t('agentsInOtherChat')
}

// The child session tails this chat's own session-scoped read accounts for: its listed rows and the lanes its graph
// holds. When no session is focused or the read fell back to global scope, rows may belong to other chats and must keep
// their parent labels.
function ownTails(payload, sessionId) {
  if (!sessionId || !payload) return new Set()
  if (safeText(payload.subagents && payload.subagents.scope) === 'global') return new Set()
  const own = new Set(
    (payload.subagents ? rows(payload.subagents.rows) : [])
      .filter(function (row) {
        return safeText(row.scope) !== 'global'
      })
      .map(function (row) {
        return safeText(row.task_id)
      })
      .filter(Boolean)
  )
  const graph = payload.delegation_graph
  if (graph && graph.status === 'active') {
    rows(graph.nodes).forEach(function (node) {
      if (safeText(node.session_tail)) own.add(safeText(node.session_tail))
    })
  }
  return own
}

// Whether AGENTS lists every chat's subagents, kept with the folds in the app's local storage.
function useAgentsScope() {
  const [all, setAll] = useState(function () {
    return readStore(AGENTS_SCOPE_STORE).all === true
  })
  return [
    all,
    function (next) {
      setAll(next)
      writeStore(AGENTS_SCOPE_STORE, { all: next })
    }
  ]
}

// Every chat's subagents: the reader's unscoped answer (`/hud` naming no session) for the focused chat's machine and
// profile. Read only while AGENTS shows them, and fail closed while the focused owner is unresolved on scoped hosts.
function useAllChatsHud(all) {
  const gateway = useValue(host.state.gateway)
  useValue(host.state.focusedSessionOwner || host.state.gateway)
  const scope = focusedHudScope()
  const unresolvedOwner = hudOwnerPending()
  const scopeKey = unresolvedOwner ? ['owner-pending'] : scope ? [scope.connectionId, scope.profile] : []
  const query = useQuery({
    queryKey: [PLUGIN_ID, 'hud-all'].concat(scopeKey),
    queryFn: function () {
      return fetchHud('', '', '', scope)
    },
    refetchInterval: pollInterval(false),
    enabled: all && gateway === 'open' && !unresolvedOwner
  })
  return all ? query : { data: undefined, error: null }
}

// This chat, or every chat: AGENTS' own control, the usage board's segmented pair.
function AgentsScope({ all, onPick }) {
  return node('span', { className: 'omh-pane-seg', role: 'group', 'aria-label': t('agentsScope') }, [
    node('button', { type: 'button', className: 'omh-pane-seg-b', 'aria-pressed': !all, onClick: function () { onPick(false) } }, t('agentsThisChat'), 'this'),
    node('button', { type: 'button', className: 'omh-pane-seg-b', 'aria-pressed': all, onClick: function () { onPick(true) } }, t('agentsAllChats'), 'all')
  ])
}

// What AGENTS lists for every chat: the unscoped read's subagents, none left out for a graph (its graph is some
// other chat's), each naming its chat. Until that read lands, or where it failed, the line says so.
function allChatsView(payload, allHud, sessionId) {
  if (!allHud.data || allHud.data.error) {
    const notice = { title: allHud.error || (allHud.data && allHud.data.error) ? t('agentsAllUnavailable') : t('agentsAllPending') }
    return { subagents: [], summary: '', empty: notice, status: notice }
  }
  const unscoped = { ...allHud.data, delegation_graph: null }
  const subagents = agentTally(unscoped).subagents
  const own = ownTails(payload, sessionId)
  return {
    subagents: subagents.map(function (row) {
      return { row, chat: agentChatLabel(row, own, sessionId) }
    }),
    summary: subagentSummary(unscoped),
    empty: subagents.length ? null : { title: t('agentsAllEmpty') },
    status: null
  }
}

// Who works for this session outside the DAG: each subagent a row (a node a run binds is drawn in DAG, not here),
// then the routes OMH dispatched, Maestro and Kanban. With every chat picked, the subagents are every chat's.
function AgentsSection({ payload, state, receivedAt, sessionId }) {
  const [all, setAll] = useAgentsScope()
  const allHud = useAllChatsHud(all)
  const tally = agentTally(payload)
  const routes = tally.routes
  const view = all
    ? allChatsView(payload, allHud, sessionId)
    : {
        subagents: tally.subagents.map(function (row) {
          return { row, chat: '' }
        }),
        summary: payload ? subagentSummary(payload) : '',
        empty: null,
        status: null
      }
  const subagents = view.subagents.slice(0, AGENT_ROWS)
  const past = view.subagents.length - subagents.length
  const now = useClock(
    routes.concat(subagents.map(function (entry) {
      return entry.row
    })).some(isRunningRow)
  )
  const extraSeconds = receivedAt ? Math.max(0, (now - receivedAt) / 1000) : 0
  const count = view.subagents.length + routes.length
  const emptyState = subagents.length || routes.length
    ? null
    : view.empty
      ? view.empty
      : view.summary
        ? { title: view.summary }
        : !all && tally.inGraph
          ? { title: t('agentsInDag', { count: tally.inGraph }), description: t('agentsInDagDescription') }
          : { title: t('agentsEmpty') }
  return jsx(Section, {
    id: 'agents',
    label: t('sectionAgents'),
    title: view.summary,
    count: count ? `${count}` : '',
    countClass: 'omh-pane-mono',
    control: jsx(AgentsScope, { all, onPick: setAll }, 'scope'),
    state,
    // Only rows the reader capped: the title's `+N more` is all there is to say.
    empty: emptyState,
    children: [
      view.status && routes.length ? jsx(EmptyLine, view.status, 'all-status') : null,
      ...subagents.map(function (entry, index) {
        return jsx(RouteRow, { row: entry.row, extraSeconds, native: true, chat: entry.chat }, `sub-${safeText(entry.row.task_id)}-${index}`)
      }),
      exceeds(past, 0) ? div('omh-pane-more', t('subagentsMore', { count: past }), 'subs-past') : null,
      ...routes.map(function (row, index) {
        return jsx(RouteRow, { row, extraSeconds }, `${safeText(row.task_id)}-${index}`)
      }),
      routes.length && tally.hidden ? div('omh-pane-more', t('subagentsMore', { count: tally.hidden }), 'routes-more') : null
    ]
  })
}

const NO_TURNS = []

function readTurns(sessionId) {
  return turnClock.turns[sessionId] || NO_TURNS
}

// The first-token waits this window timed for one chat, kept current as turns end.
function useTurns(sessionId) {
  const [turns, setTurns] = useState(function () {
    return readTurns(sessionId)
  })
  useEffect(
    function () {
      const sync = function () {
        setTurns(readTurns(sessionId))
      }
      turnListeners.add(sync)
      sync()
      return function () {
        turnListeners.delete(sync)
      }
    },
    [sessionId]
  )
  return turns
}

// Which tokens the board counts: the chat's own, or with its subagents' lanes.
function UsageScope({ withSubs, count, onPick }) {
  return node('span', { className: 'omh-pane-seg', role: 'group', 'aria-label': t('ubScope') }, [
    node('button', { type: 'button', className: 'omh-pane-seg-b', 'aria-pressed': !withSubs, onClick: function () { onPick(false) } }, t('ubMain'), 'main'),
    node('button', { type: 'button', className: 'omh-pane-seg-b', 'aria-pressed': withSubs, disabled: !count, onClick: function () { onPick(true) } }, t('ubWithSubs', { count }), 'subs')
  ])
}

const SOURCE_WORDS = { gateway: 'ubSourceGateway', recorded: 'ubSourceRecorded', stream: 'ubSourceStream' }

// The focused chat's own figures, first in the pane. The host's atoms are read
// as the host holds them; an older host lacks some, and a hook cannot be
// skipped, so there the read lands on the gateway atom and its value is ignored.
// Three feeds answer, and the board names the one its tokens came from: the
// gateway's `session.stats` (the agent's own counters, the cache split
// included), Hermes' recorded row (the reader's `session_usage`), the stream.
function UsageBoard({ saved, stored, graph }) {
  const gateway = useValue(host.state.gateway)
  const streamRead = useValue(host.state.focusedUsage || host.state.gateway)
  const runtimeRead = useValue(host.state.focusedSessionId || host.state.gateway)
  const busyRead = useValue(host.state.busy || host.state.gateway)
  const [withSubs, setWithSubs] = useState(false)
  const live = host.state.focusedUsage && streamRead && typeof streamRead === 'object' ? streamRead : null
  const runtime = host.state.focusedSessionId && typeof runtimeRead === 'string' ? runtimeRead : ''
  const busy = host.state.busy ? busyRead === true : false
  const turns = useTurns(runtime)
  const asks = gateway === 'open' && !!runtime && typeof host.request === 'function'
  const sameChat = function (previous, before) {
    return before && before.queryKey[2] === runtime ? previous : undefined
  }
  // Asked again whenever the stream counts another call; never shown under another chat.
  const counters = useQuery({
    queryKey: [PLUGIN_ID, 'stats', runtime, live ? live.calls : 0],
    queryFn: function () {
      return host.request('session.stats', { session_id: runtime })
    },
    enabled: asks,
    retry: false,
    placeholderData: sameChat
  })
  // Read when a call or a compression has moved the prompt and no turn is
  // running, as the host's own gauge does, and never shown under another chat.
  const composition = useQuery({
    queryKey: [PLUGIN_ID, 'context', runtime, live ? live.calls : 0, live ? live.compressions : 0],
    queryFn: function () {
      return host.request('session.context_breakdown', { session_id: runtime })
    },
    enabled: asks && !busy,
    retry: false,
    placeholderData: sameChat
  })
  const subs = graph && typeof graph === 'object' && graph.status === 'active' ? sumUsage(lanesOf(graph).map(laneUsage)) : null
  const board = usageBoard({ live, stats: counters.data, saved, stored, breakdown: composition.data, turns, subs, withSubs })
  // The prompt's parts as one bar in the card; what the prompt leaves of the window is the empty end.
  const bar = node(
    'div',
    { className: 'omh-pane-dv-stack' },
    board.parts
      .map(function (part, index) {
        return node('i', { className: `omh-pane-ub-c${index % PART_TONES}`, style: { flexGrow: part.tokens } }, [], part.id)
      })
      .concat(board.free ? [node('i', { style: { flexGrow: board.free } }, [], 'free')] : [])
  )
  const legend = node(
    'div',
    { className: 'omh-pane-dv-legend omh-pane-ub-legend' },
    board.parts
      .flatMap(function (part, index) {
        return [
          node('span', { className: `omh-pane-dv-legend-k omh-pane-ub-c${index % PART_TONES}` }, [span('omh-pane-dv-swatch', ''), span('omh-pane-dv-chip-t', part.label)], `k-${part.id}`),
          span('omh-pane-dv-legend-n', tokenCountText(part.tokens), `n-${part.id}`),
          span('omh-pane-dv-legend-p', percentText(part.share), `p-${part.id}`)
        ]
      })
      .concat(
        board.free
          ? [
              node('span', { className: 'omh-pane-dv-legend-k' }, [span('omh-pane-dv-chip-t', t('ubFree'))], 'k-free'),
              span('omh-pane-dv-legend-n', tokenCountText(board.free), 'n-free'),
              span('omh-pane-dv-legend-p', percentText(board.free / board.window), 'p-free')
            ]
          : []
      )
  )
  // The board keeps the tokens, their split, the cache hit, the cost, the speed and the first-token wait; the card has every other figure, where they
  // came from and what the prompt is made of.
  const card = {
    title: board.model || t('sectionUsage'),
    aside: board.calls ? t('ubCalls', { count: board.calls }) : '',
    meta: board.source ? t(SOURCE_WORDS[board.source]) : '',
    rows: board.cells.map(function (cell) {
      return cell.value === '—' && !cell.sub ? null : [cell.label, cell.value, null, cell.sub]
    }),
    body: div(
      'omh-pane-tip-stack',
      [
        div('omh-pane-tip-label', [span('', t('ubParts'), 'l'), span('omh-pane-mono', board.parts.length ? (board.window ? `~${tokenCountText(board.sum)} / ${tokenCountText(board.window)}` : `~${tokenCountText(board.sum)}`) : '—', 'n')], 'head'),
        board.parts.length ? bar : null,
        board.parts.length ? legend : div('omh-pane-tip-note', t('ubPartsPending'), 'pending')
      ],
      'parts'
    ),
    note: t('ubNote')
  }
  const subCount = subs ? subs.lanes : 0
  const scope = jsx(UsageScope, { withSubs: withSubs && exceeds(subCount, 0), count: subCount, onPick: setWithSubs }, 'scope')
  return jsx(Section, {
    id: 'usage',
    label: t('sectionUsage'),
    title: board.model,
    count: board.calls ? t('ubCalls', { count: board.calls }) : '',
    // Folded, the redesigned shell's usage is its one line; the classic shell's keeps its call count and its control.
    summary: board.empty || !redesignedShell() ? '' : [`${tokensText(board.dial.total)} ${t('figTokens')}`, board.cost].filter(Boolean).join(', '),
    control: node('span', { className: 'omh-pane-controls' }, [scope]),
    children: [
      node('div', { className: 'omh-pane-dv' }, [
        board.empty
          ? div('omh-pane-fold', stored || runtime ? t('ubEmpty') : t('ubNoChat'), 'empty')
          : jsx(TokenFigures, { size: 'big', usage: board.dial.split, total: board.dial.total, cache: board.dial.cache || '', aside: [board.cost ? { value: board.cost } : null], split: true, pace: board.pace, card }, 'line')
      ])
    ]
  })
}

function HudPane() {
  const hud = useHud()
  const model = paneModel(hud)
  const payload = model.payload
  // Every section is drawn on every poll, in one order. Until this chat's poll
  // lands, or while the gateway is still connecting, they read as pending;
  // where the reader answered with an error, as unavailable.
  const state = payload ? '' : model.loading || hud.gateway !== 'open' ? 'pending' : 'unavailable'
  const drawn = {
    usage: jsx(UsageBoard, { saved: payload ? payload.session_usage : null, stored: hud.sessionId, graph: payload ? payload.delegation_graph : null }, 'usage'),
    catches: jsx(CatchesSection, { payload, state }, 'catches'),
    plan: jsx(PlanSection, { payload, state }, 'plan'),
    dag: jsx(DagSection, { payload, state, session: hud.sessionId, picked: hud.dagRun, onPick: hud.pickDagRun, onOpen: hud.openDagLayers, receivedAt: hud.receivedAt }, 'dag'),
    agents: jsx(AgentsSection, { payload, state, receivedAt: hud.receivedAt, sessionId: hud.sessionId }, 'agents')
  }
  const sections = sectionOrder(redesignedShell()).map(function (id) {
    return drawn[id]
  })
  return div('omh-pane', [
    jsx(Header, { model }),
    div('omh-pane-scope', scopeLabel(hud.sessionId)),
    payload ? jsx(Chips, { payload }) : null,
    div('omh-pane-rule', []),
    node('div', { className: 'omh-pane-body' }, sections),
    model.notice ? div('omh-pane-notice', model.notice) : null
  ])
}

function StatusItem() {
  const hud = useHud()
  const item = statusItem(hud)
  if (!item) return null
  const reveal = function () {
    if (typeof host.revealPane === 'function') host.revealPane(`${PLUGIN_ID}:${PANE_ID}`)
    else if (typeof host.notify === 'function') host.notify({ kind: 'info', message: item.detail })
  }
  return withTip(
    statusCard(item.parts || [item.detail]),
    node('button', { type: 'button', className: 'omh-bar', onClick: reveal }, [
      span('omh-bar-brand', t('brand')),
      ...item.segments.map(function (segment) {
        return span(`omh-bar-seg ${toneClass(segment.tone)}`, segment.text, segment.text)
      })
    ])
  )
}

// ---------------------------------------------------------------------------
// The runs feed: `/runs`, read by one poll for the whole window. The DAG
// page's list and every chat row's chip subscribe to it, so a sidebar of two
// hundred rows is still one read. It polls as the pane does (the floor at
// rest, faster while a run is moving), only while somebody reads it and the
// window is visible: a hidden window holds no timer, and the read starts
// again the moment it shows.
// ---------------------------------------------------------------------------

const runsFeed = { data: null, error: null }
const runsListeners = new Set()
let runsTimer = null
let runsReading = false
// An event arrived while a read was out: that read may predate the write, so one more follows it at once.
let runsStale = false
// Moves when the plugin is disposed, so an answer still in flight is dropped.
let runsEpoch = 0

// What one read answered: the list on success; on a transport failure the error beside the last list.
export function noteRuns(data, error) {
  if (error) {
    runsFeed.error = error
  } else {
    runsFeed.data = data
    runsFeed.error = null
  }
  runsListeners.forEach(function (listen) {
    listen()
  })
}

function windowHidden() {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden'
}

// One read, then the timer for the next: neither while nobody reads the feed or the window is hidden.
function readRuns() {
  runsTimer = null
  if (runsReading || !runsListeners.size || windowHidden()) return
  const epoch = runsEpoch
  const scope = machineSelection()
  const after = function () {
    if (epoch !== runsEpoch) return
    runsReading = false
    if (runsStale) {
      runsStale = false
      if (runsTimer === null) {
        readRuns()
        return
      }
    }
    if (runsListeners.size && !windowHidden() && runsTimer === null) {
      runsTimer = setTimeout(readRuns, pagePollInterval(runsBusy(runsFeed.data)))
    }
  }
  if (!rest || (scopedRestSupported ? !machineRoute(scope) : hudOwnerPending() || host.state.gateway.get() !== 'open')) {
    after()
    return
  }
  runsReading = true
  Promise.resolve()
    .then(function () {
      return pageRead('/runs', scope, epoch)
    })
    .then(
      function (data) {
        if (epoch === runsEpoch) noteRuns(data, null)
      },
      function (error) {
        if (epoch === runsEpoch) noteRuns(null, error)
      }
    )
    .then(after)
}

// `omh_dag` wrote a run: every read that shows one looks again now, not at its next tick. The pane's and the status
// item's `/hud` and the picked run's `/run` are the host's queries, so the host's client is told they are stale (it
// reads the mounted ones again and leaves the rest for their next mount); the list is this module's own feed. The
// event's payload names the run, and nothing here trusts it: each read asks the backend as it always did.
export function onDagChanged() {
  pushSeen = true
  const client = sdk.queryClient
  if (client && typeof client.invalidateQueries === 'function') {
    // A hidden window marks what it holds as old and reads nothing: its timers are stopped, and it reads when shown.
    const refetchType = windowHidden() ? 'none' : 'active'
    client.invalidateQueries({ queryKey: [PLUGIN_ID, 'hud'], refetchType })
    client.invalidateQueries({ queryKey: [PLUGIN_ID, 'run'], refetchType })
  }
  // Nobody reads the list, or the window is hidden: the next reader's first read, or the window's return, is fresh.
  if (!runsListeners.size || windowHidden()) return
  if (runsReading) {
    runsStale = true
    return
  }
  if (runsTimer !== null) clearTimeout(runsTimer)
  readRuns()
}

function onWindowVisibility() {
  if (!windowHidden()) {
    if (runsTimer === null) readRuns()
  } else if (runsTimer !== null) {
    clearTimeout(runsTimer)
    runsTimer = null
  }
}

function stopRuns() {
  if (runsTimer !== null) clearTimeout(runsTimer)
  runsTimer = null
  if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
    document.removeEventListener('visibilitychange', onWindowVisibility)
  }
}

// The first reader starts the poll and the last one to leave stops it. Returns the reader's own leave.
export function subscribeRuns(listen) {
  runsListeners.add(listen)
  if (runsListeners.size === 1) {
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('visibilitychange', onWindowVisibility)
    }
    if (runsTimer === null) readRuns()
  }
  return function () {
    runsListeners.delete(listen)
    if (!runsListeners.size) stopRuns()
  }
}

function useRuns() {
  const [, setSeen] = useState(0)
  useEffect(function () {
    return subscribeRuns(function () {
      setSeen(function (count) {
        return count + 1
      })
    })
  }, [])
  return runsFeed
}

// The run the page shows and the node open in it. One record for the module, so a chip pressed in the sidebar or
// the pane's link picks the run before the page mounts, and the page keeps its place when it is left and reopened.
// `key` and `run` name a run as `/runs` listed it; `session` (with or without `run`) names a chat's run where the
// caller knows only the chat.
const pagePick = { key: '', run: '', session: '', node: null }
const pagePickListeners = new Set()

export function setPagePick(next) {
  const want = { key: '', run: '', session: '', node: null, ...next }
  if (pagePick.key === want.key && pagePick.run === want.run && pagePick.session === want.session && pagePick.node === want.node) return
  Object.assign(pagePick, want)
  pagePickListeners.forEach(function (listen) {
    listen()
  })
}

function usePagePick() {
  const [, setSeen] = useState(0)
  useEffect(function () {
    const sync = function () {
      setSeen(function (count) {
        return count + 1
      })
    }
    pagePickListeners.add(sync)
    return function () {
      pagePickListeners.delete(sync)
    }
  }, [])
  return pagePick
}

// Opens the DAG page on a run: the pick first, so the page mounts already showing it.
export function openDagPage(want) {
  const owner = focusedHudScope()
  if (hudOwnerPending()) {
    if (typeof host.notify === 'function') host.notify({ kind: 'info', message: t('machineOwnerPending') })
    return
  }
  if (owner && want && want.session) selectMachine(owner.connectionId, owner.profile)
  setPagePick(want)
  if (typeof host.navigate === 'function') host.navigate(PAGE_PATH)
  if (owner && !machineCatalog.ready) refreshMachines()
}

// One run in full, polled as the pane polls its own route: the floor at rest, faster while the run is moving, and
// not at all while the window is hidden (the app's query client holds interval reads then).
function useRun(key, run, moving, session) {
  const gateway = useValue(host.state.gateway)
  const scope = machineSelection()
  const owner = scope || focusedHudScope()
  const available = scope ? !!machineRoute(scope) : !scopedRestSupported && !hudOwnerPending()
  const epoch = runsEpoch
  const queryKey = [PLUGIN_ID, 'run', key, run].concat(owner ? [owner.connectionId, owner.profile, epoch] : [])
  const query = useQuery({
    queryKey,
    queryFn: function () {
      if (!available) return Promise.reject(new Error(t('machineProfilesUnavailable')))
      return pageRead(runPath(key, run), scope, epoch)
    },
    refetchInterval: pagePollInterval(moving),
    enabled: available && (scope ? true : gateway === 'open') && !!key && !!run,
    // The last answer stays up across a refetch of the same run; another run's is never shown under this one.
    placeholderData: function (previous, before) {
      return before && JSON.stringify(before.queryKey) === JSON.stringify(queryKey) ? previous : undefined
    }
  })
  const detail = available && query.data && query.data.run
  if (detail && (detail.key !== key || detail.run !== run || (session && detail.session !== session))) {
    return { data: { error: t('pgChangedRun') }, error: null, receivedAt: 0 }
  }
  return { data: available ? query.data : undefined, error: available ? query.error : null, receivedAt: Number.isFinite(query.dataUpdatedAt) ? query.dataUpdatedAt : 0 }
}

// ---------------------------------------------------------------------------
// The DAG page
// ---------------------------------------------------------------------------

// Both chat links follow the recorded id and the same connection as the run, even if
// another chat now has focus. Do not let a stale button open an ambient session.
function runChatAction(entry, nodeId, session, errorKey) {
  const scope = machineSelection() || focusedHudScope()
  const route = machineRoute(scope)
  const epoch = runsEpoch
  if (!session || typeof host.openSession !== 'function' || (scope && !route)) return null
  const previousPick = JSON.stringify(pagePick)
  return async function () {
    try {
      if (epoch !== runsEpoch) throw new Error(t('machineProfilesUnavailable'))
      if (route) {
        const routes = await host.profileRoutes(scope.connectionId)
        if (!rows(routes).some(function (item) {
          return item.connectionId === scope.connectionId && item.profile === scope.profile && item.targetProfile === route.targetProfile && item.mode === route.mode
        })) throw new Error(t('machineProfilesUnavailable'))
      }
      if (epoch !== runsEpoch || (scope && !machineRoute(scope))) throw new Error(t('machineProfilesUnavailable'))
      if (previousPick !== JSON.stringify(pagePick)) throw new Error(t('pgChangedRun'))
      // Freeze the automatic choice too: the list can reorder while the user reads the chat.
      setPagePick({ key: entry.key, run: entry.run, node: nodeId })
      const options = { awaitHydration: true, expectHistory: true }
      if (route) options.route = { ...route }
      await host.openSession(session, options)
    } catch (error) {
      if (typeof host.notify === 'function') host.notify({ kind: 'error', message: t(errorKey, { message: errorText(error) }) })
    }
  }
}

function OriginalChat({ entry, nodeId }) {
  const open = runChatAction(entry, nodeId, entry.session, 'pgOriginalFailed')
  return open ? node('button', { type: 'button', className: 'omh-pane-page-act omh-pane-original', onClick: open }, t('pgOriginal')) : null
}

function pageCaption(label, count, key) {
  return div('omh-pane-page-cap', [span('', label, 'label'), count ? span('omh-pane-page-cap-n omh-pane-mono', count, 'count') : null], key)
}

// Which chat a run belongs to: the focused one by name, any other by the short id the pane's cards use.
function chatLabel(session, focused) {
  if (!session) return ''
  return session === focused ? t('scopeSession') : t('dgSession', { tail: session.split('_').pop().slice(0, 8) })
}

// A run as a row, in the AGENTS rows' shape: glyph, title, done/total; its chat, its state, when.
function RunRow({ entry, current, focused, now }) {
  return node(
    'button',
    {
      type: 'button',
      className: 'omh-agent omh-pane-page-run',
      'data-run': entry.run,
      'data-state': entry.state,
      'aria-current': current ? 'true' : undefined,
      onClick: function () {
        setPagePick({ key: entry.key, run: entry.run })
      }
    },
    [
      span(`omh-agent-glyph ${toneClass(entry.tone)}`, entry.glyph),
      span('omh-agent-title', entry.title),
      span('omh-agent-id omh-pane-mono', `${entry.counts.done}/${entry.counts.total}`),
      node('div', { className: 'omh-agent-sub' }, [
        span('omh-agent-route', chatLabel(entry.session, focused)),
        span(`omh-agent-state ${toneClass(entry.tone)}`, quietWord(entry.state, entry.word)),
        span('omh-agent-figure omh-pane-mono', runWhen(entry, now))
      ])
    ]
  )
}

// The list column: one plain line where there is nothing to list (`line` says why, `pending` until the first read
// lands), else the live runs, then the earlier ones, then whether the backend cut the list.
function RunList({ model, pending, line, notice, current, focused }) {
  const now = Date.now() / 1000
  const group = function (label, entries) {
    if (!entries.length) return []
    return [pageCaption(label, `${entries.length}`, `cap-${label}`)].concat(
      entries.map(function (entry) {
        return jsx(RunRow, { entry, current: !!current && current.key === entry.key && current.run === entry.run, focused, now }, `${entry.key}|${entry.run}`)
      })
    )
  }
  let body
  if (pending) body = [jsx(Skeleton, { className: 'omh-pane-skeleton', style: { width: '60%' } }, 'skeleton'), node('p', { className: 'omh-pane-page-line' }, t('sectionPending'), 'pending')]
  else if (line) body = [node('p', { className: 'omh-pane-page-line' }, line, 'state')]
  else if (!model.live.length && !model.earlier.length) body = [jsx(EmptyLine, { title: t('pgEmptyTitle'), description: t('pgEmptyDescription') }, 'empty')]
  else body = group(t('pgLive'), model.live).concat(group(t('pgEarlier'), model.earlier))
  return node('div', { className: 'omh-pane-page-list' }, [
    ...body,
    !pending && !line && model.truncated ? node('p', { className: 'omh-pane-page-line' }, t('pgTruncated'), 'truncated') : null,
    notice ? node('p', { className: 'omh-pane-page-line' }, notice, 'notice') : null
  ])
}

const VERDICT_TONES = { verified: 'ok', reported: 'muted', verify_failed: 'error' }
const CRITERION_MARKS = { met: ['✓', 'ok', 'pgCriterionReported'], unmet: ['✕', 'error', 'pgCriterionUnmet'], unobserved: ['?', 'warn', 'pgCriterionUnobserved'] }

// A summary points to the record that justifies it. Only name a consequence
// when the detail contains the whole active graph and a direct dependency.
function reviewState(state) {
  if (SATISFIED_NODE_STATES.has(state)) return stateWord('done')
  if (state === 'held') return t('rvHeld')
  if (state === 'returned') return t('rvReturned')
  if (state === 'cancelled') return t('rvCancelledStep')
  return stateWord(state === 'handed_out' ? 'dispatched' : state)
}

function reviewNodes(detail) {
  return rows(detail.nodes).filter(function (item) {
    return safeText(item.id) && item.state !== 'superseded'
  })
}

function wholeReview(detail, nodes) {
  const run = detail.run
  return !detail.truncated && !run.truncated && run.counts && nodes.length === run.counts.total
}

export function runReview(detail) {
  const run = detail && !detail.error && detail.run
  const result = function (text, tone, item) {
    return { text, tone, node: item ? safeText(item.id) : '' }
  }
  if (!run) return result('', '')
  if (run.state === 'unavailable') return result(t('rvUnavailable'), '')
  if (run.state === 'cancelled') return result(t('rvCancelled'), '')
  if (run.state === 'paused') return result(t('rvPaused'), 'warn')
  if (run.state === 'done') {
    if (run.verdict === 'verified') return result(t('rvPassed'), 'ok')
    if (run.verdict === 'reported') return result(t('rvReported'), 'muted')
    if (run.verdict === 'unverified' || run.verdict === 'inconclusive') {
      const criteria = rows(run.criteria)
      const gap = criteria.find(function (item) { return item.verdict === 'unmet' }) ||
        criteria.find(function (item) { return item.verdict === 'unobserved' })
      const criterion = gap && (safeText(gap.text) || safeText(gap.id))
      return result(criterion ? t(gap.verdict === 'unmet' ? 'rvUnmet' : 'rvUnobserved', { criterion }) : t('rvUnverified'), 'warn')
    }
  }

  const nodes = reviewNodes(detail)
  const first = function (state) { return nodes.find(function (item) { return item.state === state }) }
  const problem = nodes.find(function (item) { return item.state === 'failed' || item.state === 'blocked' })
  if (!problem && run.verdict === 'verify_failed') return result(t('pgVerdictVerifyFailed'), 'error')
  const focus = problem || first('parked') || first('running') || first('interrupted') ||
    first('returned') || first('handed_out') || first('ready') || first('waiting') || first('held')
  if (!focus) return result('', '')
  const step = safeText(focus.label) || safeText(focus.id)
  const state = reviewState(focus.state)
  if (problem && wholeReview(detail, nodes)) {
    const waiting = nodes.find(function (item) {
      return (item.state === 'held' || item.state === 'waiting') && nodeDeps(item).includes(focus.id)
    })
    if (waiting) return result(t('rvDependency', { step, state, next: safeText(waiting.label) || safeText(waiting.id) }), 'error', focus)
  }
  const wake = focus.state === 'parked' && stamp(focus.parked && focus.parked.wake_at)
  if (wake && Number.isFinite(new Date(wake * 1000).getTime())) return result(t('rvCheck', { step, time: clockText(wake, true) }), 'warn', focus)
  const tone = problem ? 'error' : focus.state === 'running' ? 'accent' : 'warn'
  return result(t('rvResult', { step, state }), tone, focus)
}

// Remember only the last detail actually displayed in this window, by source,
// profile and run. No labels, prompts, handoffs or additional reads. The page
// uses the query receipt clock (ms), independent of the agent's clock (s).
const runSnapshots = new Map()
const REVIEW_HISTORY_LIMIT = 24

function reviewKey(entry) {
  const scope = machineSelection() || focusedHudScope()
  const connection = scope ? scope.connectionId : host.state.connectionId && host.state.connectionId.get()
  const profile = scope ? scope.profile : host.state.gatewayProfile && host.state.gatewayProfile.get()
  return connection && profile && entry && entry.key && entry.run
    ? JSON.stringify([runsEpoch, connection, profile, entry.key, entry.run])
    : ''
}

function reviewSnapshot(entry, detail, receivedAt) {
  const run = detail && !detail.error && detail.run
  if (!run || run.key !== entry.key || run.run !== entry.run || run.state === 'unavailable' ||
      !stamp(receivedAt) || !stamp(run.updated)) return null
  const nodes = reviewNodes(detail)
  if (!wholeReview(detail, nodes) || !nodes.length) return null
  const steps = new Map()
  for (const item of nodes) {
    const id = safeText(item.id)
    if (steps.has(id) || !own(RUN_NODE_VIEW, item.state)) return null
    const attempts = rows(item.attempts)
    const attempt = attempts[attempts.length - 1]
    steps.set(id, { state: item.state, number: attempt ? wholeCount(attempt.n) || attempts.length : 0 })
  }
  return { receivedAt, updated: run.updated, verdict: safeText(run.verdict), steps }
}

function reviewChanges(before, after, detail, onPick) {
  if (!before || !after || !exceeds(after.receivedAt, before.receivedAt) ||
      exceeds(before.updated, after.updated) || before.steps.size !== after.steps.size) return null
  const changes = []
  for (const item of reviewNodes(detail)) {
    const id = safeText(item.id)
    const prior = before.steps.get(id)
    const next = after.steps.get(id)
    if (!prior || exceeds(prior.number, next.number)) return null
    if (prior.state === next.state && prior.number === next.number) continue
    const label = safeText(item.label) || id
    const state = reviewState(next.state)
    const attempt = next.number !== prior.number ? t('rvAttempt', { number: next.number }) : ''
    changes.push(node('button', {
      type: 'button', className: 'omh-pane-change', onClick: function () { onPick(id) }
    }, t('rvResult', { step: label, state: [state, attempt].filter(Boolean).join(' · ') }), id))
  }
  if (before.verdict && after.verdict && before.verdict !== after.verdict) {
    changes.push(span('omh-pane-change-verdict', enumWord('pgVerdict', after.verdict), 'verdict'))
  }
  if (!changes.length) return null
  return div('omh-pane-changes', [
    span('omh-pane-changes-since', t('rvSince', { time: clockText(before.receivedAt / 1000, true) }), 'since'),
    ...changes.slice(0, 2),
    exceeds(changes.length, 2) ? span('omh-pane-changes-more', t('rvMore', { count: changes.length - 2 }), 'more') : null
  ])
}

export function RunChanges({ detail, entry, stale, onPick, receivedAt }) {
  const key = reviewKey(entry)
  // Freeze the comparison point on entry. Visible updates advance only the
  // history for the next visit. Ignore cached answers and late, older reads.
  const start = function () { return { key, before: runSnapshots.get(key), visible: !windowHidden() } }
  const [visit, setVisit] = useState(start)
  useEffect(function () {
    if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') return
    const sync = function () { setVisit(start()) }
    document.addEventListener('visibilitychange', sync)
    return function () { document.removeEventListener('visibilitychange', sync) }
  }, [key])
  const current = key && visit.visible && !stale && !windowHidden() ? reviewSnapshot(entry, detail, receivedAt) : null
  const last = runSnapshots.get(key)
  const older = current && last && (exceeds(last.receivedAt, current.receivedAt) || exceeds(last.updated, current.updated))
  useEffect(function () {
    if (!current || older || windowHidden() || key !== reviewKey(entry)) return
    runSnapshots.delete(key)
    runSnapshots.set(key, current)
    if (exceeds(runSnapshots.size, REVIEW_HISTORY_LIMIT)) runSnapshots.delete(runSnapshots.keys().next().value)
  }, [key, detail, receivedAt, stale, visit])
  return visit.key === key && !older ? reviewChanges(visit.before, current, detail, onPick) : null
}

// The run's verdict (`dag_run.goal_verdict`) with why it is not verified, and each criterion as a row.
function RunVerdict({ run }) {
  const verdict = safeText(run.verdict)
  const criteria = rows(run.criteria)
  if (!verdict && !criteria.length) return null
  const reasons = verdictReasons(run.verdict_reasons, verdict)
  const met = criteria.filter(function (item) { return item.verdict === 'met' })
  const observed = met.filter(function (item) { return item.evidence === 'observed' }).length
  return [
    verdict
      ? div('omh-pane-page-sec omh-pane-page-verdict', [
          span('omh-pane-page-cap', t('pgVerdict'), 'label'),
          span(`omh-pane-page-verdict-w ${toneClass(VERDICT_TONES[verdict] || 'warn')}`, enumWord('pgVerdict', verdict), 'word'),
          ...reasons.map(function (reason, index) {
            return span('omh-pane-mono', reason, `why-${index}`)
          })
        ], 'verdict')
      : null,
    criteria.length
      ? node('details', { className: 'omh-pane-criteria', open: run.state === 'done' && verdict !== 'verified' && !exceeds(criteria.length, 3) }, [
          node('summary', {}, [
            span('', t('pgCriteria'), 'caption'),
            span('omh-pane-summary-meta', t('rrProgress', { done: met.length, total: criteria.length, observed, reported: met.length - observed }), 'count')
          ], 'cap'),
          ...criteria.map(function (item, index) {
            const mark = own(CRITERION_MARKS, item.verdict) ? CRITERION_MARKS[item.verdict] : ['○', 'muted', 'pgCriterionOpen']
            const word = item.verdict === 'met' && item.evidence === 'observed' ? 'pgCriterionObserved' : mark[2]
            return div('omh-pane-page-crit', [
              span(toneClass(mark[1]), mark[0], 'mark'),
              span('omh-pane-page-crit-id', safeText(item.id), 'id'),
              span('omh-pane-page-crit-text', sanitizeText(item.text).slice(0, GOAL_CHARS), 'text'),
              span(`omh-pane-page-crit-w ${toneClass(mark[1])}`, t(word), 'word')
            ], `crit-${index}`)
          })
        ], 'criteria')
      : null
  ].filter(Boolean)
}

// The picked run's head: its name and state, its counts, whose chat it is and when it ran, then its goal.
// Each segment is an observed count. The unfilled remainder may include work that has
// not been dispatched, so it is deliberately unlabeled.
function ProgressTrack({ counts }) {
  if (!counts.total) return null
  const groups = ['done', 'running', 'parked', 'failed']
  const seen = groups.reduce(function (sum, key) { return sum + counts[key] }, 0)
  if (exceeds(seen, counts.total)) return null
  return node('div', { className: 'omh-pane-progress', 'aria-hidden': true }, groups.map(function (key) {
    return counts[key] ? node('i', { 'data-part': key, style: { flexBasis: `${counts[key] * 100 / counts.total}%` } }, [], key) : null
  }))
}

// The list groups ready, waiting and held. Split that bucket only when
// the full detail accounts for every step, including every pending one.
function pendingCounts(counts, detail) {
  const fallback = [['waiting', counts.waiting]]
  if (!counts.waiting || !detail) return fallback
  const nodes = reviewNodes(detail)
  if (!wholeReview(detail, nodes)) return fallback
  const ready = countOf(nodes, function (item) { return item.state === 'ready' })
  const held = countOf(nodes, function (item) { return item.state === 'held' })
  const waiting = countOf(nodes, function (item) { return item.state === 'waiting' })
  if (ready + held + waiting !== counts.waiting) return fallback
  return [['ready', ready], ['held', held], ['waiting', waiting]]
}

function RunHead({ entry, detail, focused, review, onPick, nodeId, stale }) {
  const counts = entry.counts
  const said = [
    ['running', counts.running],
    ['dispatched', counts.out - counts.running],
    ['failed', counts.failed],
    ['parked', counts.parked],
    ...pendingCounts(counts, detail)
  ]
    .filter(function (item) {
      return exceeds(item[1], 0)
    })
    .map(function (item) {
      return t('dagStateCount', { count: item[1], state: reviewState(item[0]) })
    })
  return div('omh-pane-page-runhead', [
    div('omh-pane-page-runline', [
      node('h2', { className: 'omh-pane-page-name' }, entry.title, 'name'),
      span(`omh-pane-page-state ${toneClass(entry.tone)}`, `${entry.glyph} ${entry.word}`, 'state'),
      stale ? null : jsx(OriginalChat, { entry, nodeId }, 'original')
    ], 'line'),
    entry.goal && entry.goal !== entry.title ? node('p', { className: 'omh-pane-page-goal' }, entry.goal, 'goal') : null,
    review.text && !stale
      ? node(review.node ? 'button' : 'p', {
          className: 'omh-pane-review',
          'data-tone': review.tone,
          ...(review.node ? { type: 'button', onClick: function () { onPick(review.node) } } : {})
        }, [span('', review.text, 'text'), review.node ? span('omh-pane-jump', '↗', 'jump') : null], 'review')
      : null,
    jsx(ProgressTrack, { counts }, 'track'),
    div('omh-pane-page-meta', [
      span('', t('dagDone', { done: counts.done, total: counts.total }), 'done'),
      ...said.map(function (text, index) {
        return span('', text, `count-${index}`)
      }),
      entry.session ? withTip(entry.session, span('', chatLabel(entry.session, focused)), 'chat') : null,
      entry.started === null ? null : span('', `${t('dgStartedAt')} ${clockText(entry.started, true)}`, 'started'),
      entry.ended === null ? null : span('', `${t('dgEndedAt')} ${clockText(entry.ended, true)}`, 'ended')
    ], 'meta'),
    stale ? node('p', { className: 'omh-pane-stale', role: 'status' }, t('rrStale'), 'stale') : null
  ])
}

const ATTEMPT_TONES = { open: 'accent', accepted: 'ok', carried: 'ok', failed: 'error', blocked: 'error', parked: 'warn' }

// `12/3 14:02:11–12/3 14:10:42`; an attempt still out ends `now`.
function attemptSpan(attempt) {
  if (attempt.started === null) return ''
  return `${clockText(attempt.started, true)}–${attempt.ended === null ? t('dgNow') : clockText(attempt.ended, true)}`
}

function parkLine(park) {
  return [park.handle ? `${t('pgParkHandle')} ${park.handle}` : '', park.wakeAt === null ? '' : `${t('pgParkWake')} ${clockText(park.wakeAt, true)}`, park.wakeAsked === null ? '' : `${t('pgParkAsked')} ${clockText(park.wakeAsked, true)}`]
    .filter(Boolean)
    .join(' · ')
}

function pageFact(label, value, lead) {
  // A node with no provider on record has no provider line: a dash is a row to read that says nothing.
  if (!value) return null
  return node('div', { className: 'omh-pane-dv-fact' }, [span('omh-pane-dv-fact-l', label), span('omh-pane-dv-fact-v', lead ? [lead, value] : value)], label)
}

// A pull or merge request the node wrote down. It is a link only where its address passed `safeLink` and the host
// has its external-link door; anything else is the address as plain text. The address is checked again at the press.
function RunLink({ item }) {
  if (!item.link || !openExternal) return span('omh-pane-page-link omh-pane-page-link-off', item.link ? item.link.href : item.text)
  return withTip(
    item.link.href,
    node(
      'button',
      {
        type: 'button',
        className: 'omh-pane-page-link',
        'data-kind': item.kind,
        onClick: function () {
          const checked = safeLink(item.link.href)
          if (checked && openExternal) openExternal(checked.href)
        }
      },
      item.link.label
    )
  )
}

// The open node, beside the graph or under it: what it is, each attempt, what it is parked on, what it handed back,
// the pull requests it named, and the way into its child's chat.
function RunRelations({ dag, lane, onPick }) {
  return [[lane.parents, 'dgDependsOn'], [lane.children, 'rrFollowing']].map(function (pair) {
    const [ids, label] = pair
    if (!ids.length) return null
    return div('omh-pane-relations', [
      span('omh-pane-dv-sec-l', t(label), 'caption'),
      node('div', {
        className: 'omh-pane-dv-links',
        // The dependency button disappears when its destination opens.
        // Keep focus inside the same inspector, never on the document body.
        onClickCapture: function (event) {
          if (!event.target.closest('button')) return
          const sheet = event.currentTarget.closest('.omh-pane-page-node')
          if (sheet) {
            sheet.scrollTop = 0
            sheet.focus({ preventScroll: true })
          }
        }
      }, ids.map(function (id) { return laneLink(dag, id, onPick) }), 'links')
    ], label)
  })
}

function RunNode({ entry, view, lane, dag, onPick, onClose, stale }) {
  const openChild = !stale && runChatAction(entry, view.id, view.childSession, 'pgOpenChildFailed')
  const status = ['ready', 'held'].includes(lane.status) ? stepWord(lane)
    : lane.status && lane.status !== lane.state ? `${lane.word} · ${stateWord(lane.status)}` : lane.word
  // The close button's tip names Esc, and the sheet is not inside the graph that listens for it: a press with the
  // focus on the handoff, a link or the child's button closes it here.
  const close = function (event) {
    const target = event && event.currentTarget
    const work = target && target.closest('.omh-pane-page-work')
    const origin = work && work.querySelector('.omh-pane-dv-card[aria-pressed=true],.omh-pane-step[aria-pressed=true]')
    onClose()
    if (origin) origin.focus({ preventScroll: true })
  }
  const onKey = function (event) {
    if (event.key !== 'Escape') return
    event.stopPropagation()
    close(event)
  }
  return node('section', {
    className: 'omh-pane-page-node', 'data-node': view.id, onKeyDown: onKey,
    'aria-label': t('rrStage') + ' · ' + view.label, tabIndex: -1
  }, div('omh-pane-stage-body', [
    node('div', { className: 'omh-pane-dv-head' }, [
      span(`omh-pane-dv-badge ${toneClass(lane.tone)}`, `${lane.glyph} ${status}`),
      span('omh-pane-dv-name', view.label),
      withTip(
        'Esc',
        node(
          'button',
          {
            type: 'button',
            className: 'omh-pane-dv-x',
            onClick: close
          },
          t('dgClose')
        ),
        'close'
      )
    ]),
    view.parked
      ? div('omh-pane-page-sec', [
          pageCaption(t('pgParked'), '', 'cap'),
          node('div', { className: 'omh-pane-page-facts' }, [
            pageFact(t('pgParkHandle'), view.parked.handle),
            pageFact(t('pgParkWake'), view.parked.wakeAt === null ? '' : clockText(view.parked.wakeAt, true)),
            view.parked.wakeAsked === null ? null : pageFact(t('pgParkAsked'), clockText(view.parked.wakeAsked, true)),
            view.parked.parksLeft === null ? null : pageFact(t('pgParksLeft'), `${view.parked.parksLeft}`)
          ])
        ], 'parked')
      : null,
    div('omh-pane-page-sec', [
      pageCaption(t('pgAttempts'), view.attempts.length ? `${view.attempts.length}` : '', 'cap'),
      view.attempts.length
        ? view.attempts.slice().reverse().map(function (attempt, index) {
            return div('omh-pane-page-att', [
              span('omh-pane-page-att-n', `#${attempt.n}`, 'n'),
              span(`omh-pane-page-att-state ${toneClass(ATTEMPT_TONES[attempt.state] || '')}`, attempt.state === 'open' ? t('pgAttemptOpen') : stateWord(attempt.state), 'state'),
              span('omh-pane-page-att-when', attemptSpan(attempt), 'when'),
              attempt.workspace ? div('omh-pane-page-att-text', attempt.workspace, 'workspace') : null,
              attempt.summary ? div('omh-pane-page-att-text', attempt.summary, 'summary') : null,
              attempt.parked && (index || !view.parked) && parkLine(attempt.parked) ? div('omh-pane-page-att-text omh-pane-mono', parkLine(attempt.parked), 'park') : null
            ], `att-${attempt.n}`)
          })
        : node('p', { className: 'omh-pane-page-note' }, t('pgAttemptNone'), 'none')
    ], 'attempts'),
    jsx(RunRelations, { dag, lane, onPick }, 'relations'),
    node('details', { className: 'omh-pane-routing' }, [
      node('summary', {}, t('rrRouting'), 'caption'),
      node('div', { className: 'omh-pane-page-facts' }, [
        pageFact(t('pgRole'), view.role),
        // The model's own name, as every other row of the pane writes it: the provider has its cell.
        pageFact(t('pgModel'), view.model.split('/').pop(), jsx(ModelMark, { model: view.model, provider: view.provider, named: true }, 'mark')),
        pageFact(t('pgProvider'), view.provider),
        pageFact(t('pgRoute'), [view.route || view.category, view.routeWhy].filter(Boolean).join(' · '))
      ])
    ], 'routing'),
    node('details', { className: 'omh-pane-page-sec omh-pane-handoff-fold' }, [
      node('summary', {}, span('omh-pane-page-cap', t('pgHandoff')), 'cap'),
      view.handoff.present && view.handoff.text ? node('pre', { className: 'omh-pane-page-handoff', tabIndex: 0 }, view.handoff.text, 'text') : null,
      view.handoff.present
        ? view.handoff.text
          ? null
          : node('p', { className: 'omh-pane-page-note' }, t('pgHandoffEmpty'), 'empty')
        : node('p', { className: 'omh-pane-page-note' }, t('pgHandoffAbsent'), 'absent'),
      view.handoff.truncated ? node('p', { className: 'omh-pane-page-note' }, t('pgHandoffCut'), 'cut') : null
    ], 'handoff'),
    view.links.length
      ? div('omh-pane-page-sec', [
          pageCaption(t('pgLinks'), `${view.links.length}`, 'cap'),
          ...view.links.map(function (item, index) {
            return jsx(RunLink, { item }, `link-${index}`)
          })
        ], 'links')
      : null,
    openChild ? node('button', { type: 'button', className: 'omh-pane-page-act', onClick: openChild }, t('pgOpenChild'), 'child') : null
  ], view.id))
}

// The picked run: its head from the list at once, then what `/run` adds: the verdict and criteria, the graph drawn
// by the pane's own view, and the open node's detail.
function RunMain({ entry, focused, nodeId: requested, stale: listStale }) {
  const run = useRun(entry ? entry.key : '', entry ? entry.run : '', !!entry && entry.state === 'running', entry && entry.session)
  const [options, setOptions] = useDagOptions()
  if (!entry) return node('div', { className: 'omh-pane-page-main' }, [])
  const failed = run.data && run.data.error ? safeText(run.data.error) : ''
  const detail = run.data && !run.data.error && run.data.run ? run.data : null
  const head = detail ? runEntry(detail.run) : entry
  const stale = !!(listStale || run.error || failed)
  const review = runReview(detail)
  const nodeId = requested == null ? review.node : requested
  const graph = detail ? runGraph(detail) : null
  const dag = graph ? dagModel(graph) : null
  const record = dag && nodeId && dag.index[nodeId]
    ? rows(detail.nodes).find(function (item) {
        return safeText(item.id) === nodeId
      })
    : null
  const pickNode = function (id) {
    setPagePick({ key: entry.key, run: entry.run, node: id })
  }
  const dropped = detail ? supersededCount(detail) : 0
  let work
  if (failed) work = jsx(EmptyLine, { title: t('pgRunUnreadable'), description: failed }, 'failed')
  else if (!detail) work = run.error ? jsx(EmptyLine, { title: t('sectionUnavailable'), tone: 'quiet' }, 'unavailable') : jsx(Skeleton, { className: 'omh-pane-skeleton', style: { width: '60%' } }, 'pending')
  else if (!dag) work = node('p', { className: 'omh-pane-page-line' }, t('pgNoNodes'), 'none')
  else {
    work = node('div', { className: 'omh-pane-page-work', 'data-node': record ? 'true' : 'false' }, [
      div('omh-pane-page-graph', [
        // The page's head already names the run and `/run` carries no usage, so the view draws no head, figures or stats.
        jsx(DagView, { dag, summary: '', options: { ...options, figures: false, stats: false }, onOptions: setOptions, receivedAt: run.receivedAt, picked: record ? nodeId : '', onPicked: pickNode }, `dag-${entry.key}|${entry.run}`),
        dropped ? node('p', { className: 'omh-pane-page-note' }, t('pgSuperseded', { count: dropped }), 'superseded') : null,
        record ? null : node('p', { className: 'omh-pane-page-note' }, requested ? t('rrGap') : t('pgNodeHint'), 'hint')
      ], 'graph'),
      record
        ? jsx(
            RunNode,
            {
              entry: head, view: runNodeView(record),
              lane: dag.index[nodeId], dag, onPick: pickNode, stale,
              onClose: function () {
                pickNode('')
              }
            },
            `node-${entry.key}|${entry.run}`
          )
        : null
    ], 'work')
  }
  return node('div', {
    className: 'omh-pane-page-main', 'data-run': entry.run,
    onKeyDown: function (event) {
      if (record && event.key === 'Escape' && event.target.closest('.omh-pane-review,.omh-pane-change')) {
        event.stopPropagation()
        pickNode('')
      }
    }
  }, [
    entry.unlisted && !detail ? null : jsx(RunHead, { entry: head, detail, focused, review, onPick: pickNode, nodeId, stale }, 'head'),
    jsx(RunChanges, { entry, detail, receivedAt: run.receivedAt, stale, onPick: pickNode }, `changes-${entry.key}|${entry.run}`),
    detail ? jsx(RunVerdict, { run: detail.run }, `verdict-${entry.key}|${entry.run}`) : null,
    detail && run.receivedAt ? span('omh-pane-observed', t('rrSeen', { time: clockText(run.receivedAt / 1000, true) }), 'observed') : null,
    work,
    detail && run.error ? node('p', { className: 'omh-pane-page-line' }, t('noticeBackend', { message: errorText(run.error) }), 'notice') : null
  ])
}

// The page: a title line, the runs of every chat on the left, the picked run beside them.
function DagPage() {
  const catalog = useMachines()
  const appGateway = useValue(host.state.gateway)
  const gateway = catalog.scope ? 'open' : appGateway
  const stored = useValue(host.state.focusedStoredSessionId) || ''
  const feed = useRuns()
  const want = usePagePick()
  useValue(host.state.focusedSessionOwner || host.state.gateway)
  const focused = !catalog.scope || JSON.stringify(catalog.scope) === JSON.stringify(focusedHudScope()) ? stored : ''
  const ownerPending = !scopedRestSupported && hudOwnerPending()
  const unavailableScope = ownerPending || (!!catalog.scope && !machineRoute(catalog.scope))
  const answered = !unavailableScope && feed.data && !feed.data.error ? feed.data : null
  const model = runsModel(answered)
  // What stands in for the list: the gateway's state while it is not open, the pane's own words where the backend
  // did not answer, and a pending line until the first read lands.
  const failure = feed.data && feed.data.error ? safeText(feed.data.error) : feed.error ? errorText(feed.error) : ''
  const line = ownerPending ? t('machineOwnerPending') : unavailableScope ? machineScopeNotice() : gateway !== 'open' ? t('stateGateway', { state: gatewayWord(gateway) }) : answered ? '' : failure ? t('sectionUnavailable') : ''
  const pending = !line && gateway === 'open' && !answered && !failure
  const match = line || pending ? null : pickedRun(model, want)
  // A capped list is not proof of deletion. A complete key can still address one /run.
  const outside = !match && !line && !pending && model.truncated && want.key && want.run
  const entry = outside ? { key: want.key, run: want.run, session: want.session, unlisted: true } : match
  const missing = !entry && !line && !pending && !!(want.run || want.key || want.session)
  const listed = model.live.length + model.earlier.length
  return div('omh-pane omh-pane-page', div('omh-pane-layout', [
    node('header', { className: 'omh-pane-page-head' }, [
      node('h1', { className: 'omh-pane-page-title' }, t('pgTitle'), 'title'),
      jsx(MachineSelector, { catalog }, 'machines'),
      entry ? span('omh-pane-page-sub omh-pane-mono', t('pgSummary', { live: model.live.length, total: listed }), 'sub') : null
    ], 'head'),
    node('div', { className: 'omh-pane-page-body' }, [
      jsx(RunList, { model, pending, line, notice: gateway === 'open' && failure ? t('noticeBackend', { message: failure }) : '', current: entry, focused }, 'list'),
      missing
        ? node('div', { className: 'omh-pane-page-main', role: 'status' }, [
            node('p', { className: 'omh-pane-page-line' }, t('pgMissingRun'))
          ], 'missing')
        : jsx(RunMain, { entry, focused, stale: !!failure, nodeId: entry && want.run === entry.run ? want.node : null }, 'main')
    ], 'body')
  ]))
}

// What a chat row's chip says: how many nodes failed, first and in the error ink, then done/total. Two chats at 2/8
// are not in the same place when one of them has two failed nodes waiting on a person.
export function runChipParts(counts) {
  const parts = []
  if (exceeds(counts.failed, 0)) parts.push({ failed: true, text: `${LANE_GLYPHS.failed}${counts.failed}` })
  parts.push({ failed: false, text: `${counts.done}/${counts.total}` })
  return parts
}

export function runChipLabel(entry) {
  return joinParts([t('pgBadgeTip', { title: entry.title, state: entry.word }), exceeds(entry.counts.failed, 0) ? t('stateFailed', { count: entry.counts.failed }) : '', `${entry.counts.done}/${entry.counts.total}`], true)
}

// A chat row's chip: the failed count and done/total of the chat's newest live run, which opens the DAG page on it.
// Nothing for a chat with no live run, so its row keeps its exact geometry.
function RunBadge({ sessionId }) {
  const feed = useRuns()
  // Session-row slots carry only a session id, not a connection-qualified
  // owner. Do not put one machine's figures on another machine's same-id row.
  if (scopedRestSupported || hudOwnerPending() || feed.error) return null
  const epoch = runsEpoch
  const entry = feed.data && !feed.data.error ? liveRunOf(feed.data, sessionId) : null
  if (!entry) return null
  return withTip(
    runChipLabel(entry),
    node(
      'span',
      {
        className: 'omh-bar omh-bar-run',
        role: 'button',
        // The chip's text is a mark and two figures; its name says them in words.
        'aria-label': runChipLabel(entry),
        // Not a tab stop of its own: the redesigned shell's row is one button, and the page has its rail entry.
        tabIndex: -1,
        'data-run': entry.run,
        onClick: function (event) {
          // The press is the chip's, not the row's: without this it would also open the chat.
          if (event && typeof event.stopPropagation === 'function') event.stopPropagation()
          if (event && typeof event.preventDefault === 'function') event.preventDefault()
          if (epoch === runsEpoch) openDagPage({ key: entry.key, run: entry.run })
        }
      },
      runChipParts(entry.counts).map(function (part, index) {
        return span(part.failed ? 'omh-bar-run-bad' : '', part.text, `p${index}`)
      })
    )
  )
}

export default {
  id: PLUGIN_ID,
  name: 'oh-my-hermes',
  description: 'OMH plan, agent routes and status, read from the omh plugin backend inside the Hermes gateway.',
  defaultEnabled: false,
  register(ctx) {
    rest = ctx.rest
    scopedRestSupported = !!(ctx.restFeatures && ctx.restFeatures.scope)
    // On hosts without a REST scope option, ctx.rest follows the focused agent.
    // Drop the old list, detail cache identity, selection and outstanding reads together.
    const ownerAtom = host.state.focusedSessionOwner
    if (!scopedRestSupported && ownerAtom && typeof ownerAtom.subscribe === 'function') {
      let previous = JSON.stringify(focusedHudScope())
      const leave = ownerAtom.subscribe(function () {
        const next = JSON.stringify(focusedHudScope())
        if (previous === next) return
        previous = next
        resetPageScope(false)
        resumeScopedRuns()
      })
      ctx.onDispose(leave)
    }
    // The app's plugin i18n door (`createPluginI18n`): `register` takes the
    // locale bundles, `t` answers in the app's language. Older hosts lack
    // it, and the English table answers there.
    if (ctx.i18n && typeof ctx.i18n.register === 'function' && typeof ctx.i18n.t === 'function') {
      // The second argument is the redesigned shell's wording layer; a host from before it reads one argument.
      ctx.i18n.register({ en: EN, ko: KO, zh: ZH }, { redesign: REDESIGN_WORDING })
      pluginI18n = ctx.i18n
    }
    // The door a pull-request link opens through; a host without it shows the address as text.
    openExternal =
      ctx.os && typeof ctx.os.openExternal === 'function'
        ? function (url) {
            return ctx.os.openExternal(url)
          }
        : null
    const removeStyle = injectStyle()
    // The usage board's TTFT: a turn starts at `message.start`, its wait ends
    // at the first streamed text.
    if (typeof ctx.onEvent === 'function') {
      const waits = ['message.start'].concat(FIRST_TOKEN_EVENTS, TURN_END_EVENTS)
      waits.forEach(function (type) {
        ctx.onEvent(type, function (event) {
          const payload = event && event.payload && typeof event.payload === 'object' ? event.payload : {}
          if (noteTurnEvent(turnClock, type, event && event.session_id, payload.text, Date.now(), payload.turn_id)) {
            turnListeners.forEach(function (listen) {
              listen()
            })
          }
        })
      })
      // On a Hermes without the plugin event API nothing sends this, and the timers stay as they are.
      ctx.onEvent(DAG_CHANGED_EVENT, onDagChanged)
    }
    ctx.onDispose(function () {
      removeStyle()
      rest = null
      scopedRestSupported = false
      catalogGeneration += 1
      Object.assign(machineCatalog, { entries: [], routes: [], scope: null, error: '', ready: false })
      machineListeners.clear()
      pluginI18n = null
      Object.assign(turnClock, newTurnClock())
      turnListeners.clear()
      setDagOpen('', '')
      dagOpenListeners.clear()
      openExternal = null
      pageReachable = false
      runsEpoch += 1
      runSnapshots.clear()
      runsReading = false
      runsStale = false
      pushSeen = false
      runsListeners.clear()
      stopRuns()
      Object.assign(runsFeed, { data: null, error: null })
      pagePickListeners.clear()
      Object.assign(pagePick, { key: '', run: '', session: '', node: null })
    })
    const contributions = [
      {
        id: 'status',
        area: STATUSBAR_AREAS.right,
        order: 130,
        render: function () {
          return jsx(StatusItem, {})
        }
      },
      {
        id: PANE_ID,
        area: PANES_AREA,
        title: 'OMH',
        data: { placement: 'right', width: PANE_WIDTH },
        render: function () {
          return jsx(HudPane, {})
        }
      }
    ]
    // The DAG page and its rail entry, on a host whose SDK has both areas; an older host keeps the pane alone.
    if (typeof sdk.ROUTES_AREA === 'string' && typeof sdk.SIDEBAR_NAV_AREA === 'string') {
      contributions.push(
        {
          id: PAGE_ID,
          area: sdk.ROUTES_AREA,
          data: { path: PAGE_PATH },
          render: function () {
            return jsx(DagPage, {})
          }
        },
        { id: `${PAGE_ID}-nav`, area: sdk.SIDEBAR_NAV_AREA, data: { path: PAGE_PATH, label: t('pgTitle'), codicon: 'git-merge' } }
      )
      pageReachable = typeof host.navigate === 'function'
    }
    // The chat rows' chip opens the page, so it is contributed only where the page can be opened.
    const rowArea = sdk.SESSION_ROW_AREAS && typeof sdk.SESSION_ROW_AREAS.trailing === 'string' ? sdk.SESSION_ROW_AREAS.trailing : ''
    if (pageReachable && rowArea) {
      contributions.push({
        id: `${PAGE_ID}-row`,
        area: rowArea,
        data: {
          render: function (props) {
            return jsx(RunBadge, { sessionId: props ? props.sessionId : '' })
          }
        }
      })
    }
    ctx.registerMany(contributions)
  }
}
