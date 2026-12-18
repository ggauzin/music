import { bindChart, bindHeatmap, chart } from './charts.js'
import {
  esc, icon, overview, rankings, player, mini, progress, kinds, goalList, historyRows, outcomes, empty, cover,
  artists, tidyCard, decisionBar, row, removalGroups, shortcuts, ago, number, percent,
} from './views.js'
import { sampleStats, sampleGoals, sampleHistory, setSampleGoal, demo } from './demo.js'

const $ = selector => document.querySelector(selector)
const page = $('#page')
const modal = $('dialog')
const routes = {
  now: { title: 'Now', nav: 'Now' },
  tidy: { title: 'Tidy up', nav: 'Tidy up' },
  library: { title: 'Library', nav: 'Library' },
  insights: { title: 'Insights', nav: 'Insights' },
}
const legacy = { overview: 'insights', history: 'insights/history', goals: 'insights/goals' }
const pageSize = 30
const store = localStorage.getItem('tempo.key') ? localStorage : sessionStorage
let key = store.getItem('tempo.key')
let account, stats, goals = [], plays, more
let days = 7, metric = 'minutes', group = 'tracks', expanded = false, outcome = ''
let generation = 0, stream, now = null, lastPoll = 0, refreshTimer
const prefs = JSON.parse(localStorage.getItem('tempo.prefs') || '{}')
prefs.playlists ??= true
prefs.audition ??= false
prefs.view ??= 'card'
const savePrefs = () => localStorage.setItem('tempo.prefs', JSON.stringify(prefs))

// ---------- data access: the real server, or the in-tab demo ----------
async function api(path, method = 'GET', body, token = key, extra = {}) {
  const response = await fetch('/api/v1/' + path, {
    method, headers: { 'X-API-Key': token, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body), signal: extra.keepalive ? undefined : AbortSignal.timeout(60000),
    cache: 'no-store', ...extra,
  })
  if (!response.ok) {
    if (response.status === 401) throw new Error('Invalid API key. Check API_KEY on your server.')
    const data = await response.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed (' + response.status + ').')
  }
  return response.status === 204 ? null : response.json()
}

const chunked = (list, size) => Array.from({ length: Math.ceil(list.length / size) }, (_, i) => list.slice(i * size, (i + 1) * size))

// Bound to one API key, so an action always finishes (or is undone) on the server it started on.
const serverFor = token => {
  const call = (path, method, body, extra) => api(path, method, body, token, extra)
  return {
    candidates: () => call('skips/candidates'),
    library: params => call('library/tracks?' + new URLSearchParams(params)),
    remove: async (ids, playlists, keepalive) => {
      const out = []
      for (const part of chunked(ids, 500))
        out.push(...(await call('tracks/remove', 'POST', { track_ids: part, include_playlists: playlists }, { keepalive })).removed)
      return out
    },
    keep: async (ids, keep = true) => {
      for (const part of chunked(ids, 500)) await call('tracks/keep?keep=' + keep, 'POST', { track_ids: part })
    },
    restore: async ids => {
      const restored = []
      for (const part of chunked(ids, 1000)) restored.push(...(await call('removals/restore', 'POST', { removal_ids: part })).restored)
      return { restored }
    },
    removals: () => call('skips/removals'),
    recentSkips: () => call('plays/recent-skips?limit=5'),
    dislike: (playlists, trackId) => call('now-playing/dislike', 'POST', { skip: true, include_playlists: playlists, track_id: trackId }),
    player: action => call('player/' + action, 'POST'),
    playTrack: id => call('player/play-track', 'POST', { track_id: id }),
  }
}
let server = Object.assign(serverFor(key), { token: key })
const backend = () => key ? server : demo

// ---------- toast with undo ----------
let toastTimer, toastPaused = false
function toast(message, undo = false) {
  clearTimeout(toastTimer)
  const box = $('#toast')
  box.innerHTML = `<span>${message}</span>${undo ? '<button data-action="undo">' + icon('undo') + 'Undo</button>' : ''}`
  box.classList.add('show')
  const hide = () => { if (!toastPaused) { box.classList.remove('show'); box.innerHTML = '' } else toastTimer = setTimeout(hide, 1500) }
  toastTimer = setTimeout(hide, undo ? 6000 : 4000)
}
$('#toast').onpointerenter = $('#toast').onfocusin = () => { toastPaused = true }
$('#toast').onpointerleave = $('#toast').onfocusout = () => { toastPaused = false }
const fail = error => toast(esc(error.message || String(error)))

// ---------- removals: optimistic, batched for 5 s so undo is free ----------
const undoStack = []   // undo stack: {kind, tracks, ids, removalIds, pending, via, playlists, due, source, index}
const GRACE_MS = 5000
let pending = [], flushTimer, flushing = Promise.resolve()
let session = { removed: 0, kept: 0 }
const pendingIds = () => new Set(pending.flatMap(a => a.ids))

// Each removal waits its full grace period; the timer fires for the oldest one.
function scheduleFlush() {
  clearTimeout(flushTimer)
  if (!pending.length) return
  flushTimer = setTimeout(() => flush(false, true), Math.max(0, Math.min(...pending.map(a => a.due)) - Date.now()))
}

// Flushes run one after another, so awaiting flush() means everything queued so far has reached the server.
function flush(keepalive = false, dueOnly = false) {
  clearTimeout(flushTimer)
  const ready = dueOnly ? pending.filter(a => a.due <= Date.now()) : pending
  pending = pending.filter(a => !ready.includes(a))
  for (const a of ready) a.pending = false
  // Group by where and how each action was made: its server (or demo) and its playlist setting.
  const groups = new Map()
  for (const a of ready) {
    const k = groups.get(a.via)?.get(a.playlists) ?? []
    if (!groups.has(a.via)) groups.set(a.via, new Map())
    groups.get(a.via).set(a.playlists, [...k, a])
  }
  const jobs = [...groups].flatMap(([via, byPref]) => [...byPref].map(([playlists, batch]) => () => send(via, playlists, batch, keepalive)))
  flushing = flushing.then(() => Promise.all(jobs.map(job => job())))
  scheduleFlush()
  return flushing
}

async function send(via, playlists, batch, keepalive) {
  const ids = batch.flatMap(a => a.ids)
  try {
    const removed = await via.remove(ids, playlists, keepalive)
    for (const a of batch) {
      a.removalIds = removed.filter(r => a.ids.includes(r.track_id)).flatMap(r => r.removal_ids)
      a.result = removed.filter(r => a.ids.includes(r.track_id))
    }
    const lists = removed.reduce((n, r) => n + r.playlists.length, 0)
    if (batch.length === 1 && removed.length === 1 && lists)
      toast(`Removed <b>${esc(removed[0].name)}</b> · Liked Songs + ${lists} playlist${lists > 1 ? 's' : ''}`, true)
    refreshCounts()
  } catch (error) {
    for (const a of batch) {
      const i = undoStack.indexOf(a)
      if (i >= 0) undoStack.splice(i, 1)
      putBack(a)
    }
    fail(error)
  }
}
// Leaving the page can't wait for the grace period.
addEventListener('pagehide', () => flush(true))
document.addEventListener('visibilitychange', () => { if (document.hidden) flush(true) })

function removeTracks(tracks, source, index) {
  const action = { kind: 'remove', tracks, ids: tracks.map(t => t.track_id), pending: true, source, index,
    via: backend(), playlists: prefs.playlists, due: Date.now() + GRACE_MS }
  undoStack.push(action)
  pending.push(action)
  session.removed += tracks.length
  const recent = undoStack.slice(-5).filter(a => a.kind === 'remove' && a.pending).length
  toast(tracks.length > 1 ? `Removed ${tracks.length} tracks` :
    recent > 1 ? `Removed ${recent} tracks · latest <b>${esc(tracks[0].name)}</b>` : `Removed <b>${esc(tracks[0].name)}</b>`, true)
  scheduleFlush()
  navigator.vibrate?.(10)
}

async function keepTracks(tracks, source, index) {
  // Remember which tracks were already kept, so undo only un-keeps the ones this action changed.
  const fresh = tracks.filter(t => !t.protected)
  const action = { kind: 'keep', tracks, ids: tracks.map(t => t.track_id), fresh, source, index, via: backend() }
  undoStack.push(action)
  session.kept += tracks.length
  for (const t of tracks) t.protected = true
  toast(tracks.length > 1 ? `Keeping ${tracks.length} tracks` : `Keeping <b>${esc(tracks[0].name)}</b>. It won’t be suggested again.`, true)
  navigator.vibrate?.(10)
  try { await action.via.keep(action.ids, true) } catch (error) {
    for (const t of fresh) t.protected = false
    const i = undoStack.indexOf(action)
    if (i >= 0) undoStack.splice(i, 1)
    session.kept -= tracks.length
    putBack(action)
    fail(error)
  }
}

async function undo() {
  const action = undoStack.pop()
  if (!action) return toast('Nothing to undo.')
  try {
    if (action.kind === 'remove' && action.pending) {
      pending = pending.filter(a => a !== action)
      scheduleFlush()
      session.removed -= action.tracks.length
      toast(`Kept <b>${esc(action.tracks[0].name)}</b>${action.tracks.length > 1 ? ' and ' + (action.tracks.length - 1) + ' more' : ''}. Nothing was changed.`)
    } else if (action.kind === 'remove' || action.kind === 'dislike') {
      if (!action.removalIds) { undoStack.push(action); return toast('Still saving. Try again in a moment.') }
      // Tracks that were already gone from Liked Songs and playlists have nothing to restore.
      if (action.removalIds.length) await action.via.restore(action.removalIds)
      session.removed -= action.tracks.length
      const n = action.tracks.length
      if (action.removalIds.length) for (const t of action.tracks) t.protected = true
      toast(`Restored <b>${esc(action.tracks[0].name)}</b>${n > 1 ? ' and ' + (n - 1) + ' more' : ''}${
        action.removalIds.length ? ` and marked ${n > 1 ? 'them' : 'it'} Keep` : ''}.`)
    } else if (action.kind === 'keep') {
      const ids = action.fresh.map(t => t.track_id)
      if (ids.length) await action.via.keep(ids, false)
      session.kept -= action.tracks.length
      for (const t of action.fresh) t.protected = false
      toast('Undone.')
    }
    putBack(action)
    refreshCounts()
  } catch (error) {
    undoStack.push(action)
    fail(error)
  }
}

function putBack(action) {
  if (action.source === 'tidy' && tidy.queue) {
    const at = Math.min(action.index ?? tidy.index, tidy.queue.length)
    tidy.queue.splice(at, 0, ...action.tracks.filter(t => !tidy.queue.includes(t)))
    tidy.index = at
    if (current().route === 'tidy') renderTidy()
  } else if (action.source === 'library' && current().route === 'library') loadLibrary(true)
  else if (current().route === 'now') renderNow(true)
}

// ---------- routing and shell ----------
function current() {
  let hash = location.hash.slice(1)
  if (legacy[hash]) hash = legacy[hash]
  const [route, sub = ''] = hash.split('/')
  return Object.hasOwn(routes, route) ? { route, sub } : { route: 'now', sub: '' }
}

let candidateCount = null
function renderNav() {
  const { route } = current()
  $('nav').innerHTML = Object.entries(routes).map(([id, r], i) =>
    `<a href="#${id}" ${route === id ? 'aria-current="page"' : ''} title="${r.nav} (${i + 1})">${icon(id)}<span>${r.nav}</span>${
      id === 'tidy' && candidateCount ? `<b class="count-badge" aria-label="${candidateCount} to review">${candidateCount}</b>` : ''}</a>`).join('')
}

function renderHeader() {
  const { route, sub } = current()
  document.body.dataset.route = route
  renderNav()
  $('#account').innerHTML = key ?
    `<button data-action="account" class="pill" aria-label="Account">${icon('user')}<span>${esc(account?.spotify.user || 'Account')}</span></button>` :
    `<span class="demo">Demo</span><button class="primary" data-action="connect">Connect</button>`
  $('h1').textContent = routes[route].title
  document.title = 'Tempo · ' + routes[route].title
  const seg = (items, active, prefix) => `<div class="switch" role="tablist">${items.map(([id, label]) =>
    `<a role="tab" href="#${prefix}${id ? '/' + id : ''}" aria-selected="${active === id}">${label}</a>`).join('')}</div>`
  const select = (name, label, options, value, prefix = '') => `<label class="picker">${prefix}
    <select id="${name}" aria-label="${label}">${Object.entries(options).map(([v, text]) =>
      `<option value="${v}" ${String(value) === v ? 'selected' : ''}>${text}</option>`).join('')}</select>${icon('down')}</label>`
  $('#tools').innerHTML = {
    now: '',
    tidy: seg([['', 'To review'], ['removed', 'Removed']], sub, 'tidy') + (sub ? '' :
      `<label class="toggle" title="Also take removed tracks out of playlists you own"><input type="checkbox" id="playlists" ${prefs.playlists ? 'checked' : ''}><span></span>Also from my playlists</label>
      <button class="icon-btn" data-action="view" aria-label="${prefs.view === 'card' ? 'Show as list' : 'Show one at a time'}" title="Card or list (L)">${icon(prefs.view === 'card' ? 'list' : 'card')}</button>`),
    library: `<label class="search">${icon('search')}<input id="q" type="search" placeholder="Search Liked Songs" aria-label="Search your Liked Songs" value="${esc(lib.q)}" autocomplete="off"></label>`,
    insights: seg([['', 'Overview'], ['history', 'History'], ['goals', 'Goals']], sub, 'insights') + (
      !sub ? select('days', 'Date range', { 7: '7 days', 14: '14 days', 30: '30 days', 90: '90 days' }, days, icon('calendar')) :
      sub === 'history' ? select('outcome', 'Play outcome', { '': 'All plays', ...outcomes }, outcome) :
      '<button class="primary" data-action="add">' + icon('add') + 'Add goal</button>'),
  }[route]
  $('#notice').innerHTML = account && !account.spotify.connected ?
    `${icon('headphones')}<span>Spotify isn’t connected yet.</span><button class="primary" data-action="spotify">Connect Spotify</button>` : ''
}

// ---------- player ----------
function updatePlayer(track, polledAt = Date.now()) {
  const changed = now?.track_id !== track?.track_id || now?.is_playing !== track?.is_playing || !!now !== !!track
  now = track
  lastPoll = polledAt
  const big = $('#player'), small = $('#mini')
  if (big && (changed || !big.children.length)) big.innerHTML = player(now, !key || account?.spotify.connected)
  if (changed || !small.children.length) small.innerHTML = mini(now)
  for (const root of [big, small]) if (root) progress(root, now, Date.now() - lastPoll)
}

setInterval(() => {
  if (document.hidden) return
  if (!key) return updatePlayer(demo.now())
  for (const root of [$('#player'), $('#mini')]) if (root) progress(root, now, Date.now() - lastPoll)
}, 1000)

async function control(action) {
  if (action === 'toggle') action = now?.is_playing ? 'pause' : 'play'
  if (now && (action === 'pause' || action === 'play')) updatePlayer({ ...now, is_playing: action === 'play',
    progress_ms: Math.min(now.duration_ms, now.progress_ms + (now.is_playing ? Date.now() - lastPoll : 0)) })
  const before = now?.track_id
  try {
    await backend().player(action)
    if (key) settle(np => action === 'play' || action === 'pause' ? np?.is_playing === (action === 'play') : np?.track_id !== before)
    else updatePlayer(demo.now())
  } catch (error) { fail(error) }
}

// Spotify takes a moment to report a change. Poll quickly until it does (or ~3 s pass),
// so the player updates in well under a second instead of waiting for the next regular poll.
async function settle(changed = () => true) {
  for (const wait of [250, 350, 500, 700, 1000]) {
    await new Promise(resolve => setTimeout(resolve, wait))
    try {
      const r = await api('playback/poll', 'POST')
      updatePlayer(r.now_playing)
      if (changed(r.now_playing)) return
    } catch { return }
  }
}

let disliking = false, disliked = { id: null, at: 0 }
async function dislike() {
  if (disliking) return
  if (!now) return toast('Nothing is playing right now.')
  // Until Spotify reports the next track, "now" is still the one just removed: don't skip again.
  if (now.track_id === disliked.id && Date.now() - disliked.at < 15000) return toast('Already removed. Skipping…')
  disliking = true
  const track = now
  document.querySelectorAll('[data-action=dislike]').forEach(b => { b.disabled = true; b.classList.add('flash') })
  try {
    const via = backend()
    toast(`Removing <b>${esc(track.name)}</b>…`)
    const request = via.dislike(prefs.playlists, track.track_id)
    // The server skips first, then removes: show the next song while the removal finishes.
    if (key) settle(np => np?.track_id !== track.track_id)
    const result = await request
    const removed = result.removed
    disliked = { id: track.track_id, at: Date.now() }
    if (removed?.removal_ids?.length) {
      undoStack.push({ kind: 'dislike', tracks: [track], ids: [track.track_id], removalIds: removed.removal_ids, source: 'player', via })
      session.removed++
      toast(`Removed <b>${esc(track.name)}</b> and skipped${track.protected ? ' (it was marked Keep)' : ''}`, true)
    } else toast(`Skipped <b>${esc(track.name)}</b>. It wasn’t in your Liked Songs or playlists.`)
    navigator.vibrate?.(15)
    if (!key) updatePlayer(demo.now())
    refreshCounts()
    if (current().route === 'now') renderNow(true)
  } catch (error) { fail(error) }
  setTimeout(() => {
    disliking = false
    document.querySelectorAll('[data-action=dislike]').forEach(b => { b.disabled = false; b.classList.remove('flash') })
  }, 1500)
}

async function playTrack(id) {
  try {
    await backend().playTrack(id)
    if (!key) updatePlayer(demo.now())
    else settle(np => np?.track_id === id)
  } catch (error) { fail(error) }
}

// ---------- pages ----------
async function loadStats() {
  if (!key) return sampleStats(days)
  const window = '?days=' + days + '&calendar_days=true'
  const [summary, daily, heat, streak] = await Promise.all([
    api('stats/summary' + window), api('stats/daily?days=' + days),
    api('stats/heatmap' + window), api('stats/streaks'),
  ])
  return { summary, daily, minutes: heat.minutes, streak }
}

async function refreshCounts() {
  try {
    const list = await backend().candidates()
    candidateCount = list.filter(t => !t.protected).length
    renderNav()
    const teaser = $('#teaser')
    if (teaser) teaser.outerHTML = teaserCard()
  } catch { /* the badge is optional */ }
}

const teaserCard = () => `<section id="teaser" class="teaser">
    <div><p class="eyebrow">Tidy up</p>
    <h2>${candidateCount ? `<span class="big-num">${candidateCount}</span> track${candidateCount > 1 ? 's' : ''} you keep skipping` : 'Nothing to tidy right now'}</h2>
    <p class="help">${candidateCount ? 'Go through them one at a time. Remove, keep, or decide later. Everything can be undone.' :
      `Tracks show up here after ${account?.prune?.min_plays ?? 4}+ plays with mostly skips.`}</p></div>
    <a class="primary" href="${candidateCount ? '#tidy' : '#library'}">${candidateCount ? 'Start tidying' : 'Browse library'}${icon('arrow')}</a>
  </section>`

async function renderNow(quiet = false) {
  const id = generation
  if (!quiet) page.innerHTML = `<div class="now-layout">
      <section id="player" class="hero"></section>
      <div class="side">${teaserCard()}<section id="skipped"><div class="row"><h2>Just skipped</h2></div><p class="empty">Loading…</p></section></div>
      <div id="week" class="week"></div>
    </div>`
  if (!quiet) updatePlayer(key ? now : demo.now(), key ? lastPoll : Date.now())
  // The two cards load separately, so one failing never blanks the other.
  const skippedCard = (async () => {
    try {
      const recent = await backend().recentSkips()
      if (id !== generation || !$('#skipped')) return
      const waiting = pendingIds()
      const skipped = recent.filter(t => !waiting.has(t.track_id))
      $('#skipped').innerHTML = `<div class="row"><h2>Just skipped</h2><small>still in your music</small></div>
        ${skipped.length ? skipped.map(t => `<div class="trow compact" data-id="${esc(t.track_id)}">
          <button class="art-btn small" data-play="${esc(t.track_id)}" aria-label="Play ${esc(t.name)}">${cover(t)}<span class="play-badge">${icon('playfill')}</span></button>
          <div class="song"><strong>${esc(t.name)}</strong><span>${esc(artists(t))} · ${t.outcome === 'early_skip' ? 'skipped at ' + Math.round(t.played_ms / 1000) + 's' : 'skipped'} · ${ago(t.started_at)}</span></div>
          <button class="ghost remove" data-remove="${esc(t.track_id)}" aria-label="Remove ${esc(t.name)}" title="Remove">${icon('tidy')}</button>
        </div>`).join('') : empty('No skips lately. Nice.')}`
      skippedCache = skipped
    } catch (error) {
      if (id === generation && $('#skipped')) $('#skipped').innerHTML = `<div class="row"><h2>Just skipped</h2></div><p class="empty">${esc(error.message)}</p>`
    }
  })()
  const weekCard = (async () => {
    try {
      const data = quiet && stats ? stats : await loadStats()
      if (id !== generation || !$('#week')) return
      stats = data
      const s = stats.summary
      const hours = Math.floor(s.minutes / 60), mins = Math.round(s.minutes % 60)
      $('#week').innerHTML = [
        ['history', 'This week', hours ? `${hours}h ${mins}m` : `${mins}m`],
        ['fire', 'Streak', stats.streak.current + (stats.streak.current === 1 ? ' day' : ' days')],
        ['skip', 'Skip rate', percent(s.skip_rate)],
        ['artist', 'New artists', number(s.new_artists)],
      ].map(([sym, label, value]) => `<a class="stat" href="#insights">${icon(sym)}<span>${label}</span><strong>${value}</strong></a>`).join('')
    } catch (error) {
      if (id === generation && $('#week')) $('#week').innerHTML = `<p class="empty">Stats unavailable: ${esc(error.message)}</p>`
    }
  })()
  await Promise.all([skippedCard, weekCard])
}
let skippedCache = []

// Tidy up
const tidy = { queue: null, index: 0, selected: new Set(), focus: 0 }

async function loadTidy() {
  const id = generation
  page.innerHTML = '<p class="empty" role="status">Finding tracks you keep skipping…</p>'
  try {
    const list = await backend().candidates()
    if (id !== generation) return
    const waiting = pendingIds()  // tracks still in their undo window shouldn't come back
    tidy.queue = list.filter(t => !t.protected && !waiting.has(t.track_id))
    tidy.index = 0
    tidy.selected.clear()
    candidateCount = tidy.queue.length
    session = { removed: 0, kept: 0 }
    renderNav()
    renderTidy()
    if (prefs.audition && tidy.queue[0]) playTrack(tidy.queue[0].track_id)
  } catch (error) { showError(error) }
}

function tidyDone() {
  const decided = session.removed + session.kept
  return `<section class="done">
    <div class="done-art">${icon('keep')}</div>
    <h2>${decided ? 'All tidy. Your library sounds like you.' : candidateCount === 0 && tidy.queue.length === 0 ? 'Nothing to tidy right now' : 'All tidy.'}</h2>
    <p class="help">${decided ? `This round: ${session.removed} removed · ${session.kept} kept.` :
      `Tracks show up here after ${account?.prune?.min_plays ?? 4}+ plays with mostly skips. Keep listening and Tempo will notice.`}</p>
    <div class="row center"><a class="secondary" href="#library" data-sort="stale">Browse tracks you never play</a>
    <a class="secondary" href="#tidy/removed">See removed</a></div>
  </section>`
}

function renderTidy() {
  const { route, sub } = current()
  if (route !== 'tidy' || sub === 'removed' || !tidy.queue) return
  const q = tidy.queue
  const left = q.length - tidy.index
  const progressLine = `<p class="session" aria-live="polite">${left > 0 ? (prefs.view === 'list' ? `<b>${left}</b> to review` : `<b>${tidy.index + 1}</b> of ${q.length}`) : ''}${
    session.removed || session.kept ? ` · ${session.removed} removed · ${session.kept} kept` : ''}${
    `<button class="text-btn audition" data-action="audition" aria-pressed="${prefs.audition}" title="Auto-play each card (A)">${icon('headphones')}Audition ${prefs.audition ? 'on' : 'off'}</button>`}</p>`
  if (prefs.view === 'list') {
    const rest = q.slice(tidy.index)
    page.innerHTML = rest.length ? `${progressLine}<section class="list">
      <div class="list-head"><label class="check"><input type="checkbox" data-action="select-all" aria-label="Select all" ${tidy.selected.size === rest.length ? 'checked' : ''}><span></span></label>
      <span></span><span>Track</span><span>Skipped</span><span>Last played</span><span></span></div>
      ${rest.map(t => row(t, { selected: tidy.selected.has(t.track_id) })).join('')}</section>${bulkBar(tidy.selected)}` : tidyDone()
    return
  }
  const t = q[tidy.index]
  if (!t) { page.innerHTML = tidyDone(); return }
  page.innerHTML = `${progressLine}<div class="stage">${tidyCard(t, account?.prune?.threshold ?? 0.7)}
    ${q[tidy.index + 1] ? `<div class="peek" aria-hidden="true">${cover(q[tidy.index + 1])}<span>Up next: ${esc(q[tidy.index + 1].name)}</span></div>` : ''}
    ${decisionBar()}</div>`
  bindSwipe($('.card'))
}

function bulkBar(selected) {
  return selected.size ? `<div class="bulk" role="region" aria-label="Selection">
    <span><b>${selected.size}</b> selected</span>
    <button class="act remove" data-action="bulk-remove">${icon('tidy')}<span>Remove</span></button>
    <button class="act keep" data-action="bulk-keep">${icon('keep')}<span>Keep</span></button>
    <button class="text-btn" data-action="bulk-clear">Clear</button></div>` : ''
}

function decide(kind) {
  const t = tidy.queue?.[tidy.index]
  if (!t) return
  const card = $('.card')
  if (card?.classList.contains('leaving')) return  // already deciding this card (double press)
  const go = () => {
    if (kind === 'later') {
      tidy.queue.splice(tidy.index, 1)
      tidy.queue.push(t)
      if (tidy.queue.length === 1) tidy.index = 0
    } else {
      tidy.queue.splice(tidy.index, 1)
      if (kind === 'remove') removeTracks([t], 'tidy', tidy.index)
      else keepTracks([t], 'tidy', tidy.index)
    }
    candidateCount = tidy.queue.length
    renderNav()
    renderTidy()
    $('.card')?.focus({ preventScroll: true })
    const next = tidy.queue[tidy.index]
    if (prefs.audition && next && next !== t) playTrack(next.track_id)
  }
  if (card && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    card.classList.add('leaving', kind)
    setTimeout(go, 200)
  } else go()
}

function bindSwipe(card) {
  if (!card) return
  let x0 = null, t0 = 0, dx = 0, id = null
  card.onpointerdown = e => {
    if (e.button !== 0 || e.target.closest('button') && e.pointerType === 'mouse') return
    x0 = e.clientX; t0 = performance.now(); dx = 0; id = e.pointerId
  }
  card.onpointermove = e => {
    if (x0 == null || e.pointerId !== id) return
    dx = e.clientX - x0
    if (Math.abs(dx) > 6 && !card.hasPointerCapture(id)) try { card.setPointerCapture(id) } catch { /* pointer already gone */ }
    card.style.transform = `translateX(${dx}px) rotate(${dx / 40}deg)`
    card.style.setProperty('--remove', Math.min(1, Math.max(0, -dx / 110)))
    card.style.setProperty('--keep', Math.min(1, Math.max(0, dx / 110)))
    card.classList.add('dragging')
  }
  const end = e => {
    if (x0 == null || e.pointerId !== id) return
    const speed = Math.abs(dx) / Math.max(1, performance.now() - t0)
    x0 = null
    card.classList.remove('dragging')
    // A cancelled pointer (the browser took over to scroll) never counts as a decision.
    if (e.type === 'pointerup' && (Math.abs(dx) > 96 || (Math.abs(dx) > 30 && speed > 0.5))) {
      card.dataset.swiped = '1'
      decide(dx < 0 ? 'remove' : 'keep')
    } else {
      card.style.transform = ''
      card.style.setProperty('--remove', 0)
      card.style.setProperty('--keep', 0)
    }
  }
  card.onpointerup = card.onpointercancel = end
}

async function renderRemoved() {
  const id = generation
  page.innerHTML = '<p class="empty" role="status">Loading…</p>'
  try {
    await flush()
    const rows = await backend().removals()
    if (id !== generation) return
    page.innerHTML = `<section class="list removed">${removalGroups(rows)}</section>
      <p class="help">Removed tracks are also copied to the “Skipped Archive” playlist. Restoring a track marks it Keep.</p>`
  } catch (error) { showError(error) }
}

// Library
const lib = { sort: 'skip', q: '', items: [], total: 0, selected: new Set(), loading: false, request: 0 }
const sorts = { skip: 'Most skipped', stale: 'Never played', recent: 'Recently played', added: 'Recently added' }

async function loadLibrary(reset = true, refresh = false) {
  const id = generation
  if (lib.loading && !reset) return
  const request = ++lib.request  // a newer load (search, sort) makes older responses stale
  lib.loading = true
  if (reset) {
    lib.items = []
    lib.selected.clear()
    if (!$('#lib-list')) page.innerHTML = libraryShell()
    $('#lib-list').innerHTML = '<p class="empty" role="status">Loading your Liked Songs… (the first load can take a few seconds)</p>'
  }
  try {
    const data = await backend().library({ sort: lib.sort, q: lib.q, offset: lib.items.length, limit: 50, ...(refresh ? { refresh: true } : {}) })
    if (id !== generation || request !== lib.request) return
    const waiting = pendingIds()  // tracks still in their undo window stay hidden
    lib.items.push(...data.items.filter(t => !waiting.has(t.track_id)))
    lib.total = data.total
    renderLibraryRows()
  } catch (error) {
    if (id === generation && request === lib.request) $('#lib-list').innerHTML = `<div class="error"><p>${esc(error.message)}</p><button class="secondary" data-action="retry">Try again</button></div>`
  } finally { if (request === lib.request) lib.loading = false }
}

const libraryShell = () => `<div class="chips" role="radiogroup" aria-label="Sort">${Object.entries(sorts).map(([k, v]) =>
    `<button role="radio" data-sort="${k}" aria-checked="${lib.sort === k}">${v}</button>`).join('')}
    <button class="icon-btn" data-action="lib-refresh" aria-label="Reload from Spotify" title="Reload from Spotify">${icon('refresh')}</button></div>
  <section class="list" id="lib-list"></section><div id="lib-bulk"></div>`

function renderLibraryRows() {
  const list = $('#lib-list')
  if (!list) return
  const meta = `<div class="list-meta"><span>${number(lib.total)} ${lib.q ? 'matching' : 'Liked Songs'}</span></div>`
  list.innerHTML = lib.items.length ? meta + `<div class="list-head"><span></span><span></span><span>Track</span><span>Skipped</span><span>Last played</span><span></span></div>` +
    lib.items.map(t => row(t, { selected: lib.selected.has(t.track_id) })).join('') +
    (lib.items.length < lib.total ? '<button class="secondary more" data-action="lib-more">Load more</button>' : '') :
    empty(lib.q ? 'No Liked Songs match that search.' : 'Your Liked Songs are empty.')
  $('#lib-bulk').innerHTML = bulkBar(lib.selected)
}

// Insights (the original dashboard)
async function renderInsights(sub) {
  const id = generation
  page.innerHTML = '<p class="empty" role="status">Loading…</p>'
  try {
    if (sub === 'history') {
      const rows = await getPlays()
      if (id === generation) showHistory(rows)
    } else if (sub === 'goals') {
      const list = key ? await api('goals') : sampleGoals()
      if (id !== generation) return
      goals = list
      page.innerHTML = `<section class="goal-page">${goalList(goals, true)}</section>
        <p class="help">A listening day starts at 10 minutes of music. Weekly goals reset on Monday (${esc(timezone())}).</p>`
    } else {
      const data = await loadStats()
      if (id !== generation) return
      stats = data
      page.innerHTML = overview(stats, metric, group, expanded)
      bindChart($('#chart'), stats.daily, metric)
      bindHeatmap($('#patterns'), timezone())
    }
  } catch (error) { if (id === generation) showError(error) }
}

const timezone = () => account?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone

async function getPlays(previous = []) {
  if (!key) return sampleHistory(outcome).slice(previous.length, previous.length + pageSize + 1)
  const params = new URLSearchParams({ limit: pageSize + 1 })
  if (outcome) params.set('outcome', outcome)
  if (previous.length) params.set('before', previous.at(-1).started_at)
  return api('plays?' + params)
}

function showHistory(rows, previous = []) {
  more = rows.length > pageSize
  plays = [...previous, ...rows.slice(0, pageSize)]
  page.innerHTML = `<section class="history">${historyRows(plays, timezone())}
    ${more ? '<button class="secondary" data-action="more">Load more</button>' : ''}</section>`
}

function showError(error) {
  page.innerHTML = `<section class="error"><p>${esc(error.message)}</p>
    <button class="secondary" data-action="retry">Try again</button></section>`
}

function render() {
  ++generation
  renderHeader()
  const { route, sub } = current()
  if (route === 'now') renderNow()
  else if (route === 'tidy') sub === 'removed' ? renderRemoved() : tidy.queue ? renderTidy() : loadTidy()
  else if (route === 'library') loadLibrary(true)
  else renderInsights(sub)
}

// Read the tracker event stream with header auth so API keys stay out of URLs.
async function listen(signal) {
  while (!signal.aborted) {
    try {
      const response = await fetch('/api/v1/stream', { headers: { 'X-API-Key': key }, signal })
      if (!response.ok) throw new Error('Stream unavailable')
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffer = ''
      while (!signal.aborted) {
        const { done, value } = await reader.read()
        if (done) break
        const events = (buffer + value).split('\n\n')
        buffer = events.pop()
        for (const event of events) {
          if (signal.aborted) return
          if (event.startsWith('event: now_playing\n')) updatePlayer(JSON.parse(event.slice(event.indexOf('data: ') + 6)))
          if (event.startsWith('event: play_finished\n')) {
            clearTimeout(refreshTimer)
            refreshTimer = setTimeout(() => {
              const { route, sub } = current()
              if (route === 'now') renderNow(true)
              else if (route === 'insights' && sub !== 'goals' && (sub !== 'history' || plays?.length <= pageSize)) renderInsights(sub)
            }, 1200)
          }
        }
      }
    } catch {
      if (signal.aborted) return
    }
    await new Promise(resolve => setTimeout(resolve, 5000))
  }
}

async function start(status = null) {
  const id = ++generation
  if (server.token !== key) {
    flush()  // pending removals still go to the backend they were made on
    undoStack.length = 0  // undo never crosses from demo to a real account, or between servers
    server = serverFor(key)
    server.token = key
  }
  stream?.abort()
  clearTimeout(refreshTimer)
  account = now = null
  $('#mini').innerHTML = ''
  stats = plays = undefined
  tidy.queue = null
  goals = []
  renderHeader()
  if (key) {
    page.innerHTML = '<p class="empty">Connecting…</p>'
    try {
      const [profile, track] = await Promise.all([status || api('auth/status'), api('now-playing')])
      if (id !== generation) return
      account = profile
      updatePlayer(track)
      stream = new AbortController()
      listen(stream.signal)
    } catch (error) {
      if (id === generation) page.innerHTML = `<section class="error"><p>${esc(error.message)}</p>
        <button class="secondary" data-action="retry">Try again</button>
        <button class="secondary" data-action="connect">Change API key</button></section>`
      return
    }
  } else updatePlayer(demo.now())
  render()
  refreshCounts()
}

// ---------- dialogs ----------
function dialog(title, content, submit) {
  modal.innerHTML = `<div class="row"><h2 id="modal-title">${title}</h2>
      <button type="button" class="icon-btn" data-action="close" aria-label="Close">${icon('close')}</button></div>
      <form>${content}<div class="warning" role="alert"></div></form>`
  modal.querySelector('form').onsubmit = async e => {
    e.preventDefault()
    const button = e.submitter
    if (button) button.disabled = true
    try {
      await submit(new FormData(e.target))
      if (modal.contains(e.target)) modal.close()
    } catch (error) {
      if (modal.contains(e.target)) modal.querySelector('.warning').textContent = error.message
      if (button) button.disabled = false
    }
  }
  if (!modal.open) modal.showModal()
  modal.querySelector('[autofocus]')?.focus()
}

function connect() {
  dialog('Connect Tempo', `<p>Enter the API_KEY from your Tempo server’s .env file.</p>
    <label>API key<input name="key" type="password" required autofocus autocomplete="off"></label>
    <label class="inline"><input type="checkbox" name="remember"> Remember on this device</label>
    <p class="fine">Remembering keeps the key in this browser in plain text. Only tick it on your own devices.</p>
    <button class="primary">Connect</button>`, async data => {
    const token = data.get('key').trim()
    const form = modal.querySelector('form')
    const status = await api('auth/status', 'GET', undefined, token)
    if (!modal.open || !modal.contains(form)) return
    const target = data.get('remember') ? localStorage : sessionStorage
    sessionStorage.removeItem('tempo.key')
    localStorage.removeItem('tempo.key')
    target.setItem('tempo.key', token)
    key = token
    start(status)
  })
}

const sameHost = origin => {
  const norm = o => o.replace('//localhost', '//127.0.0.1').replace(/\/$/, '')
  return !origin || norm(origin) === norm(location.origin)
}

async function connectSpotify() {
  if (!key) return connect()
  if (!sameHost(account?.spotify_login_origin)) {
    const url = esc(account.spotify_login_origin)
    return dialog('Connect Spotify from the host computer', `<p>Spotify only lets Tempo sign in from the computer it runs on.
      Open <a class="link" href="${url}" target="_blank" rel="noopener">${url}</a> on that computer and connect there.
      After that, every device on your network sees your music.</p><button type="button" class="primary" data-action="close">Got it</button>`, () => {})
  }
  try {
    const { url } = await api('auth/spotify/authorize', 'POST')
    location.assign(url)
  } catch (error) { fail(error) }
}

function showAccount() {
  const lan = account?.lan_urls || []
  dialog('Your Tempo', `<p>${account?.spotify.connected ? 'Connected to Spotify as <b>' + esc(account.spotify.user || 'you') + '</b>.' :
    'Spotify isn’t connected yet.'}</p>
    ${lan.length ? `<div class="lan">${icon('wifi')}<div><strong>Open on your phone</strong>
      <p>Any device on the same Wi-Fi: ${lan.map(u => `<a class="link" href="${esc(u)}">${esc(u)}</a>`).join(', ')}</p></div></div>` : ''}
    <div class="row"><button type="button" class="secondary" data-action="shortcuts">${icon('keyboard')}Shortcuts</button>
    <button type="button" class="secondary" data-action="spotify">${account?.spotify.connected ? 'Reconnect' : 'Connect'} Spotify</button></div>
    <button class="danger-btn">Sign out of Tempo</button>`, () => {
    sessionStorage.removeItem('tempo.key')
    localStorage.removeItem('tempo.key')
    key = null
    start()
  })
}

function showShortcuts() {
  dialog('Keyboard shortcuts', `<div class="sheet">${shortcuts()}</div>`, () => {})
}

function editGoal(kind) {
  const g = goals.find(goal => goal.kind === kind)
  const options = Object.keys(kinds).filter(k => !goals.some(goal => goal.kind === k))
  if (!g && !options.length) return toast('All six goals are active. Select a goal to edit it.')
  const select = g ? `<p>${kinds[g.kind][0]}</p>` : `<label>Goal<select name="kind">
    ${options.map(k => `<option value="${k}">${kinds[k][0]}</option>`).join('')}</select></label>`
  dialog(g ? 'Edit goal' : 'Add goal', `${select}
    <label><span id="unit"></span><input type="number" name="target" required autofocus></label>
    ${!key ? '<p>Demo changes last until you reload.</p>' : ''}
    <div class="row">${g ? '<button type="button" class="danger-btn" data-delete="' + kind + '">Remove</button>' : ''}
    <button class="primary">Save goal</button></div>`, async data => {
    const selected = kind || data.get('kind')
    const target = Number(data.get('target')) / (selected === 'max_daily_skip_rate' ? 100 : 1)
    if (key) await api('goals', 'POST', { kind: selected, target })
    else setSampleGoal(selected, target)
    render()
  })
  const input = modal.querySelector('input')
  function configure(selected) {
    const [, unit, , initial] = kinds[selected]
    $('#unit').textContent = 'Target (' + unit + ')'
    input.step = unit === '%' ? '0.1' : '1'
    input.min = input.step
    input.max = ({ '%': 100, days: 7, min: 1440 })[unit] || ''
    input.value = g ? Number((g.target * (unit === '%' ? 100 : 1)).toFixed(3)) : initial
  }
  configure(kind || options[0])
  if (!g) modal.querySelector('select').onchange = e => configure(e.target.value)
}

function removeGoal(kind) {
  const g = goals.find(goal => goal.kind === kind)
  dialog('Remove goal?', `<p>${kinds[kind][0]} will no longer be tracked. Your listening history will stay intact.</p>
    <div class="row"><button type="button" class="secondary" data-action="close">Cancel</button><button class="primary">Remove goal</button></div>`, async () => {
    if (key) await api('goals/' + g.id, 'DELETE')
    else setSampleGoal(kind, null)
    render()
  })
}

// ---------- events ----------
const findTrack = id => tidy.queue?.find(t => t.track_id === id) || lib.items.find(t => t.track_id === id) ||
  skippedCache.find(t => t.track_id === id)

function removeFromView(ids) {
  const set = new Set(ids)
  if (tidy.queue) tidy.queue = tidy.queue.filter((t, i) => {
    if (set.has(t.track_id) && i < tidy.index) tidy.index--
    return !set.has(t.track_id)
  })
  lib.items = lib.items.filter(t => !set.has(t.track_id))
  lib.total -= ids.length
  for (const id of ids) { tidy.selected.delete(id); lib.selected.delete(id) }
}

async function bulk(kind) {
  const { route } = current()
  const selected = route === 'library' ? lib.selected : tidy.selected
  const tracks = [...selected].map(findTrack).filter(Boolean)
  if (!tracks.length) return
  if (kind === 'remove' && tracks.length >= 25) {
    return dialog(`Remove ${tracks.length} tracks?`, `<p>They’ll leave your Liked Songs${prefs.playlists ? ' and your own playlists' : ''},
      and go to the Skipped Archive playlist. You can undo this.</p>
      <div class="row"><button type="button" class="secondary" data-action="close">Cancel</button><button class="primary">Remove ${tracks.length}</button></div>`,
    async () => applyBulk(kind, tracks, route))
  }
  applyBulk(kind, tracks, route)
}

function applyBulk(kind, tracks, route) {
  const source = route === 'library' ? 'library' : 'tidy'
  if (kind === 'remove') {
    removeFromView(tracks.map(t => t.track_id))
    removeTracks(tracks, source, tidy.index)
  } else {
    keepTracks(tracks, source, tidy.index)
    if (source === 'tidy') removeFromView(tracks.map(t => t.track_id))
    else lib.selected.clear()
  }
  route === 'library' ? renderLibraryRows() : renderTidy()
}

function singleAction(kind, id) {
  const t = findTrack(id)
  if (!t) return
  const { route } = current()
  const source = route === 'library' ? 'library' : route === 'tidy' ? 'tidy' : 'now'
  const index = tidy.queue?.indexOf(t) ?? 0
  if (kind === 'remove') {
    removeFromView([id])
    skippedCache = skippedCache.filter(s => s.track_id !== id)
    document.querySelector(`#skipped .trow[data-id="${CSS.escape(id)}"]`)?.remove()
    removeTracks([t], source, index)
  } else {
    if (source === 'tidy') removeFromView([id])
    keepTracks([t], source, index)
  }
  if (route === 'library') renderLibraryRows()
  else if (route === 'tidy') renderTidy()
}

document.addEventListener('change', e => {
  const t = e.target
  if (t.id === 'days') { days = Number(t.value); render() }
  else if (t.id === 'outcome') { outcome = t.value; render() }
  else if (t.id === 'playlists') { prefs.playlists = t.checked; savePrefs() }
  else if (t.dataset.select) {
    const set = current().route === 'library' ? lib.selected : tidy.selected
    t.checked ? set.add(t.dataset.select) : set.delete(t.dataset.select)
    t.closest('.trow').classList.toggle('selected', t.checked)
    const bar = current().route === 'library' ? $('#lib-bulk') : null
    if (bar) bar.innerHTML = bulkBar(set)
    else { const old = $('.bulk'); old ? (set.size ? old.outerHTML = bulkBar(set) : old.remove()) : page.insertAdjacentHTML('beforeend', bulkBar(set)) }
  } else if (t.dataset.action === 'select-all') {
    for (const q of tidy.queue.slice(tidy.index)) t.checked ? tidy.selected.add(q.track_id) : tidy.selected.delete(q.track_id)
    renderTidy()
  }
})

let searchTimer
document.addEventListener('input', e => {
  if (e.target.id !== 'q') return
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => { lib.q = e.target.value; loadLibrary(true) }, 250)
})

document.addEventListener('click', async e => {
  const button = e.target.closest('button, a[data-sort]')
  if (!button || button.disabled) return
  const data = button.dataset
  if (button.matches('a[data-sort]')) { lib.sort = data.sort; return }
  if (data.metric) {
    metric = data.metric
    $('#chart').innerHTML = chart(stats, metric)
    bindChart($('#chart'), stats.daily, metric)
    $('#chart [aria-pressed=true]').focus({ preventScroll: true })
  } else if (data.group || data.action === 'expand') {
    expanded = !data.group && !expanded
    group = data.group || group
    $('#rankings').innerHTML = rankings(stats.summary, group, expanded)
    $('#rankings ' + (data.group ? '[aria-pressed=true]' : '.text-btn')).focus({ preventScroll: true })
  } else if (data.edit || data.action === 'add') editGoal(data.edit)
  else if (data.delete) removeGoal(data.delete)
  else if (data.remove) singleAction('remove', data.remove)
  else if (data.keep) singleAction('keep', data.keep)
  else if (data.play) playTrack(data.play)
  else if (data.restore) {
    button.disabled = true
    try {
      await backend().restore(data.restore.split(',').map(Number))
      toast('Restored and marked Keep.')
      tidy.queue = null
      renderRemoved()
    } catch (error) { fail(error); button.disabled = false }
  } else if (data.sort) {
    lib.sort = data.sort
    page.querySelectorAll('[data-sort]').forEach(b => b.setAttribute('aria-checked', b === button))
    loadLibrary(true)
  } else switch (data.action) {
    case 'close': modal.close(); break
    case 'connect': connect(); break
    case 'account': showAccount(); break
    case 'shortcuts': showShortcuts(); break
    case 'retry': start(); break
    case 'spotify': connectSpotify(); break
    case 'undo': undo(); break
    case 'dislike': dislike(); break
    case 'toggle': case 'next': case 'previous': control(data.action); break
    case 'remove': case 'keep': case 'later': decide(data.action); break
    case 'preview': { const t = tidy.queue?.[tidy.index]; if (t && !$('.card')?.dataset.swiped) playTrack(t.track_id); break }
    case 'view': prefs.view = prefs.view === 'card' ? 'list' : 'card'; savePrefs(); renderHeader(); renderTidy(); break
    case 'audition': prefs.audition = !prefs.audition; savePrefs(); renderTidy()
      if (prefs.audition && tidy.queue?.[tidy.index]) playTrack(tidy.queue[tidy.index].track_id); break
    case 'bulk-remove': bulk('remove'); break
    case 'bulk-keep': bulk('keep'); break
    case 'bulk-clear': (current().route === 'library' ? lib.selected : tidy.selected).clear()
      current().route === 'library' ? renderLibraryRows() : renderTidy(); break
    case 'lib-more': button.disabled = true; loadLibrary(false); break
    case 'lib-refresh': loadLibrary(true, true); break
    case 'more': {
      button.disabled = true
      try {
        const id = generation
        const rows = await getPlays(plays)
        if (id === generation) showHistory(rows, plays)
      } catch (error) { fail(error); button.disabled = false }
    }
  }
})

document.addEventListener('keydown', e => {
  if (e.defaultPrevented || e.metaKey || e.altKey || (e.ctrlKey && e.key.toLowerCase() !== 'z')) return
  const typing = e.target.closest?.('input, select, textarea, [contenteditable]') && e.target.type !== 'checkbox'
  if (modal.open || typing) return
  const { route, sub } = current()
  const tidyCards = route === 'tidy' && !sub && prefs.view === 'card' && tidy.queue?.[tidy.index]
  const tidyList = route === 'tidy' && !sub && prefs.view === 'list'
  const k = e.key
  const run = fn => { e.preventDefault(); fn() }
  if (e.ctrlKey) return run(undo)
  if (e.shiftKey && k === 'ArrowRight') return run(() => control('next'))
  if (e.shiftKey && k === 'ArrowLeft') return run(() => control('previous'))
  if (tidyCards) {
    if (['r', 'R', 'Delete', 'Backspace', 'ArrowLeft'].includes(k)) return run(() => decide('remove'))
    if (['k', 'K', 'ArrowRight'].includes(k)) return run(() => decide('keep'))
    if (['n', 'N', 'ArrowDown'].includes(k)) return run(() => decide('later'))
    if (k === ' ' && !e.target.closest('button, a, input')) return run(() => playTrack(tidy.queue[tidy.index].track_id))
  }
  if (tidyList && (k === 'x' || k === 'X')) {
    const box = e.target.closest?.('.trow')?.querySelector('input[type=checkbox]')
    if (box) return run(() => box.click())
  }
  if (tidyList && (k === 'ArrowDown' || k === 'ArrowUp')) {
    const rows = [...page.querySelectorAll('.trow')]
    const i = rows.indexOf(e.target.closest?.('.trow'))
    const next = rows[k === 'ArrowDown' ? i + 1 : Math.max(0, i - 1)]
    if (next) return run(() => next.querySelector('input').focus())
  }
  if (route === 'tidy' && !sub && (k === 'l' || k === 'L')) return run(() => $('[data-action=view]')?.click())
  if (route === 'tidy' && !sub && (k === 'a' || k === 'A')) return run(() => $('[data-action=audition]')?.click())
  if (k === ' ' && !e.target.closest('button, a, input')) return run(() => control('toggle'))
  if (k === 'd' || k === 'D') return run(dislike)
  if (k === 'u' || k === 'U') return run(undo)
  if (k === '?') return run(showShortcuts)
  if (k === '/') return run(() => { location.hash = '#library'; setTimeout(() => $('#q')?.focus(), 60) })
  if (['1', '2', '3', '4'].includes(k)) return run(() => { location.hash = '#' + Object.keys(routes)[Number(k) - 1] })
})

document.addEventListener('error', e => {
  if (e.target.matches?.('.cover img')) e.target.parentNode.innerHTML = icon('note')
  if (e.target.matches?.('.backdrop img')) e.target.remove()
}, true)

// Infinite scroll for the library.
addEventListener('scroll', () => {
  if (current().route !== 'library' || lib.loading || lib.items.length >= lib.total) return
  if (innerHeight + scrollY > document.body.offsetHeight - 600) loadLibrary(false)
}, { passive: true })

window.onhashchange = () => {
  const hash = location.hash.slice(1)
  if (legacy[hash]) return location.replace('#' + legacy[hash])
  modal.close()
  window.scrollTo(0, 0)
  if (key && !account) start()
  else render()
}
if (new URLSearchParams(location.search).has('spotify')) window.history.replaceState(null, '', location.pathname + location.hash)
if (legacy[location.hash.slice(1)]) location.replace('#' + legacy[location.hash.slice(1)])
start()
