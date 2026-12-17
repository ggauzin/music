import { bindChart, bindHeatmap, chart } from './charts.js'
import { esc, icon, overview, rankings, player, progress, kinds, goalList, historyRows, outcomes } from './views.js'
import { sampleStats, sampleGoals, samplePlayer, sampleHistory, setSampleGoal } from './demo.js'

const $ = selector => document.querySelector(selector)
const page = $('#page')
const modal = $('dialog')
const pages = { overview: 'Listening overview', history: 'Listening history', goals: 'Listening goals' }
const pageSize = 30
let key = sessionStorage.getItem('tempo.key')
let account, stats, goals = [], plays, more
let days = 7, metric = 'minutes', group = 'tracks', expanded = false, outcome = ''
let generation = 0, stream, now = null, lastPoll = 0, refreshTimer, toastTimer
const current = () => Object.hasOwn(pages, location.hash.slice(1)) ? location.hash.slice(1) : 'overview'
const timezone = () => account?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone

async function api(path, method = 'GET', body, token = key) {
  const response = await fetch('/api/v1/' + path, {
    method, headers: { 'X-API-Key': token, 'Content-Type': 'application/json' },
    body: JSON.stringify(body), signal: AbortSignal.timeout(30000), cache: 'no-store',
  })
  if (!response.ok) {
    if (response.status === 401) throw new Error('Invalid API key. Check API_KEY on your server.')
    const data = await response.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Tracker request failed (' + response.status + ').')
  }
  return response.status === 204 ? null : response.json()
}

function toast(message) {
  clearTimeout(toastTimer)
  $('#toast').textContent = message
  toastTimer = setTimeout(() => { $('#toast').textContent = '' }, 3500)
}

function renderHeader() {
  const route = current()
  $('nav').innerHTML = Object.keys(pages).map(id =>
    `<a href="#${id}" ${route === id ? 'aria-current="page"' : ''}>${icon(id)}${id}</a>`).join('')
  $('#account').innerHTML = key ?
    `<button data-action="account" class="secondary">${icon('user')}<span>${esc(account?.spotify.user || 'Account')}</span>${icon('down')}</button>` :
    `<span class="demo">Demo mode</span><button class="primary" data-action="connect">Connect ${icon('external')}</button>`
  $('h1').textContent = pages[route]
  document.title = 'Tempo · ' + pages[route]
  const select = (name, label, options, value, prefix = '') => `<label class="picker">${prefix}
    <select id="${name}" aria-label="${label}">${Object.entries(options).map(([v, text]) =>
      `<option value="${v}" ${String(value) === v ? 'selected' : ''}>${text}</option>`).join('')}</select>${icon('down')}</label>`
  $('#tools').innerHTML = {
    overview: select('days', 'Date range', { 7: 'Last 7 days', 14: 'Last 14 days', 30: 'Last 30 days', 90: 'Last 90 days' }, days, icon('calendar')),
    history: select('outcome', 'Play outcome', { '': 'All plays', ...outcomes }, outcome),
    goals: '<button class="primary" data-action="add">' + icon('add') + 'Add goal</button>',
  }[route]
  $('#notice').innerHTML = route !== 'overview' && account && !account.spotify.connected ?
    'Spotify is disconnected. <button data-action="spotify">Connect Spotify ' + icon('external') + '</button>' : ''
}

async function loadStats() {
  if (!key) return sampleStats(days)
  const window = '?days=' + days + '&calendar_days=true'
  const [summary, daily, heat, streak] = await Promise.all([
    api('stats/summary' + window), api('stats/daily?days=' + days),
    api('stats/heatmap' + window), api('stats/streaks'),
  ])
  return { summary, daily, minutes: heat.minutes, streak }
}

function updatePlayer(track, polledAt = Date.now()) {
  const root = $('#player')
  const redraw = !root?.children.length || now?.track_id !== track?.track_id || now?.is_playing !== track?.is_playing
  now = track
  lastPoll = polledAt
  if (!root) return
  if (redraw) root.innerHTML = player(now, account?.spotify.connected)
  progress(root, now, Date.now() - lastPoll)
}

setInterval(() => {
  const root = $('#player')
  if (!root || document.hidden) return
  if (!key) updatePlayer(samplePlayer())
  else progress(root, now, Date.now() - lastPoll)
}, 1000)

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

const getGoals = () => key ? api('goals') : sampleGoals()

async function render(quiet = false) {
  const id = ++generation
  const route = current()
  if (!quiet) {
    renderHeader()
    page.innerHTML = '<p class="empty" role="status">Loading…</p>'
  }
  try {
    if (route === 'history') {
      const rows = await getPlays()
      if (id === generation) showHistory(rows)
    } else if (route === 'goals') {
      const list = await getGoals()
      if (id !== generation) return
      goals = list
      page.innerHTML = `<section class="goal-page">${goalList(goals, true)}</section>
        <p class="help">A listening day starts at 10 minutes of music. Weekly goals reset on Monday (${esc(timezone())}).</p>`
    } else {
      const [data, list] = await Promise.all([loadStats(), getGoals()])
      if (id !== generation) return
      stats = data
      goals = list
      page.innerHTML = overview(stats, goals, metric, group, expanded)
      bindChart($('#chart'), stats.daily, metric)
      bindHeatmap($('#patterns'), timezone())
      if (key) updatePlayer(now, lastPoll)
      else updatePlayer(samplePlayer())
    }
  } catch (error) {
    if (id !== generation) return
    if (quiet) return toast('Could not refresh. Showing the last loaded data.')
    page.innerHTML = `<section class="error"><p>${esc(error.message)}</p>
      <button class="secondary" data-action="retry">Try again</button></section>`
  }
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
              if (current() !== 'history' || plays?.length <= pageSize) render(true)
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
  stream?.abort()
  clearTimeout(refreshTimer)
  account = now = null
  stats = plays = undefined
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
  }
  render()
}

function dialog(title, content, submit) {
  modal.innerHTML = `<div class="row"><h2 id="modal-title">${title}</h2>
      <button data-action="close" aria-label="Close">${icon('close')}</button></div>
      <form>${content}<div class="warning" role="alert"></div></form>`
  modal.querySelector('form').onsubmit = async e => {
    e.preventDefault()
    const button = e.submitter
    button.disabled = true
    try {
      await submit(new FormData(e.target))
      if (modal.contains(e.target)) modal.close()
    } catch (error) {
      if (modal.contains(e.target)) modal.querySelector('.warning').textContent = error.message
      button.disabled = false
    }
  }
  if (!modal.open) modal.showModal()
  modal.querySelector('[autofocus]')?.focus()
}

function connect() {
  dialog('Connect tracker', `<p>Enter the API_KEY from your music-habits server. It stays in this browser tab.</p>
    <label>API key<input name="key" type="password" required autofocus autocomplete="off"></label>
    <button class="primary">Connect</button>`, async data => {
    const token = data.get('key').trim()
    const form = modal.querySelector('form')
    const status = await api('auth/status', 'GET', undefined, token)
    if (!modal.open || !modal.contains(form)) return
    sessionStorage.setItem('tempo.key', token)
    key = token
    start(status)
  })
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
    <div class="row">${g ? '<button type="button" class="danger" data-delete="' + kind + '">Remove</button>' : ''}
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
    <div class="row"><button type="button" data-action="close">Cancel</button><button class="primary">Remove goal</button></div>`, async () => {
    if (key) await api('goals/' + g.id, 'DELETE')
    else setSampleGoal(kind, null)
    render()
  })
}

function showAccount() {
  dialog('Tracker account', `<p>${account?.spotify.connected ? 'Connected to Spotify as ' + esc(account.spotify.user || 'listener') :
    'Spotify is disconnected.'}</p>
    <div class="row"><button type="button" class="secondary" data-action="spotify">${account?.spotify.connected ? 'Reconnect' : 'Connect'} Spotify</button>
    <button class="primary">Sign out</button></div>`, () => {
    sessionStorage.removeItem('tempo.key')
    key = null
    start()
  })
}

document.addEventListener('change', e => {
  if (e.target.id === 'days') days = Number(e.target.value)
  else if (e.target.id === 'outcome') outcome = e.target.value
  else return
  render()
})

document.addEventListener('click', async e => {
  const button = e.target.closest('button')
  if (!button || button.disabled) return
  const data = button.dataset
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
  else if (data.action === 'close') modal.close()
  else if (data.action === 'connect') connect()
  else if (data.action === 'account') showAccount()
  else if (data.action === 'retry') start()
  else if (data.action === 'spotify' || data.action === 'more') {
    button.disabled = true
    try {
      if (data.action === 'spotify') {
        const { url } = await api('auth/spotify/authorize', 'POST')
        location.assign(url)
      } else {
        const id = generation
        const rows = await getPlays(plays)
        if (id === generation) showHistory(rows, plays)
      }
    } catch (error) {
      if (modal.open) modal.querySelector('.warning').textContent = error.message
      else toast(error.message)
      button.disabled = false
    }
  }
})

document.addEventListener('error', e => {
  if (e.target.matches?.('.cover img')) e.target.parentNode.innerHTML = icon('note')
}, true)
window.onhashchange = () => {
  modal.close()
  window.scrollTo(0, 0)
  if (key && !account) start()
  else render()
}
if (new URLSearchParams(location.search).has('spotify')) history.replaceState(null, '', location.pathname)
start()
