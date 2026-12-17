import { chart, heatmap, trend, number, percent } from './charts.js'
export { number, percent }

const paths = {
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  history: 'M3 4v5h5 M3.5 9a9 9 0 1 1 0 6 M12 7v5l3 2',
  goals: 'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0 M17.5 12a5.5 5.5 0 1 1-11 0 5.5 5.5 0 1 1 11 0 M13 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0',
  calendar: 'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2 M3 10h18M8 3v4m8-4v4',
  down: 'M6 9l6 6 6-6',
  external: 'M6 18 18 6M6 6h12v12',
  arrow: 'M3 12h17m-6-6 6 6-6 6',
  close: 'M6 6l12 12M6 18 18 6',
  add: 'M12 4v16M4 12h16',
  note: 'M9 17V5l12-2v12M9 17a3.5 3 0 1 1-7 0 3.5 3 0 1 1 7 0m12-2a3.5 3 0 1 1-7 0 3.5 3 0 1 1 7 0',
  play: 'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0 M10 8l6 4-6 4z',
  artist: 'M14 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M3 20v-1a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v1M20 6v6m-3-3h6',
  skip: 'M4 5l11 7-11 7zM19 5v14',
  fire: 'M12 2c1 6-4 6-3 11-2-1-3-3-3-4-7 13 13 17 13 5 0-5-4-9-7-12z',
  check: 'M4 12l5 5L20 6',
  edit: 'M4 16 16 4q2-2 4 0t0 4L8 20l-5 1zM14 6l4 4',
  user: 'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0',
  now: 'M9 18V6l11-2v12M9 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0m11-2a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  tidy: 'M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 10v6M14 10v6',
  library: 'M4 4v16M9 4v16M14 4.5l5 15.5',
  insights: 'M4 20V10M10 20V4M16 20v-7M22 20H2',
  dislike: 'M10 15v4a3 3 0 0 0 3 3l4-9V2H5.7a2 2 0 0 0-2 1.7l-1.4 9A2 2 0 0 0 4.3 15zM17 2h3a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-3',
  keep: 'M12 21s-8-5.2-8-11a4.5 4.5 0 0 1 8-2.8A4.5 4.5 0 0 1 20 10c0 5.8-8 11-8 11z',
  shield: 'M12 3l8 3v6c0 5-3.4 8-8 9-4.6-1-8-4-8-9V6z',
  later: 'M12 5v14M5 12l7 7 7-7',
  undo: 'M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3',
  prev: 'M19 5v14L8 12zM5 5v14',
  next: 'M5 5v14l11-7zM19 5v14',
  pause: 'M8 5v14M16 5v14',
  playfill: 'M7 4.5v15l12.5-7.5z',
  search: 'M16.5 10.5a6 6 0 1 1-12 0 6 6 0 1 1 12 0M15 15l5.5 5.5',
  list: 'M8 6h13M8 12h13M8 18h13M3.5 6h0M3.5 12h0M3.5 18h0',
  card: 'M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM3 15h18',
  keyboard: 'M3 6h18v12H3zM7 10h0M11 10h0M15 10h0M7 14h10',
  wifi: 'M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h0',
  headphones: 'M3 18v-6a9 9 0 0 1 18 0v6M21 19a2 2 0 0 1-2 2h-1v-6h3zM3 19a2 2 0 0 0 2 2h1v-6H3z',
  refresh: 'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7',
}
const filled = new Set(['playfill', 'prev', 'next'])
export const icon = key => `<svg class="icon" viewBox="0 0 24 24" fill="${filled.has(key) ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[key]}"/></svg>`
export const esc = s => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
export const clock = ms => Math.floor(ms / 60000) + ':' + String(Math.floor(ms / 1000) % 60).padStart(2, '0')
export const empty = text => `<p class="empty">${text}</p>`
export const artists = t => Array.isArray(t.artists) ? t.artists.join(', ') : t.artists

export function cover(t) {
  const img = t.image_url?.startsWith('https://') ? `<img alt="" src="${esc(t.image_url)}">` : ''
  return `<span class="cover art${t.art ?? ''}">${img || (t.art == null ? icon('note') : '')}</span>`
}

export function openTrack(t) {
  const url = t.track_id ? 'track/' + encodeURIComponent(t.track_id) :
    'search/' + encodeURIComponent(t.name + ' ' + artists(t))
  return `<a class="open" href="https://open.spotify.com/${url}" target="_blank" rel="noopener" aria-label="Open in Spotify" title="Open in Spotify">${icon('external')}</a>`
}

export function backdrop(t) {
  if (!t) return ''
  const img = t.image_url?.startsWith('https://') ? `<img alt="" src="${esc(t.image_url)}">` : ''
  return `<div class="backdrop art${img ? '' : t.art ?? 0}" aria-hidden="true">${img}</div>`
}

export function controls(t, big = false) {
  const playing = t?.is_playing
  return `<div class="controls${big ? ' big' : ''}">
    <button class="round" data-action="previous" aria-label="Previous track" title="Previous (Shift+←)">${icon('prev')}</button>
    <button class="round main" data-action="toggle" aria-label="${playing ? 'Pause' : 'Play'}" title="Play/pause (Space)">${icon(playing ? 'pause' : 'playfill')}</button>
    <button class="round" data-action="next" aria-label="Next track" title="Next (Shift+→)">${icon('next')}</button>
  </div>`
}

export function player(t, connected) {
  const title = !t ? 'Playback' : t.is_playing ? 'Now playing' : 'Paused'
  return `${backdrop(t)}<div class="row"><h2><span class="equalizer ${t?.is_playing ? 'moving' : ''}"><i></i><i></i><i></i><i></i></span>${title}${t?.device ? '<small>on ' + esc(t.device) + '</small>' : ''}</h2>
      ${t ? openTrack(t) : ''}</div>
    <div class="sleeve" aria-hidden="true"><div class="disc"></div>${cover(t || { art: 0 })}</div>
    ${t ? `<div class="song"><strong>${esc(t.name)}</strong><span>${esc(artists(t))}</span></div>
      <div class="progress"><div></div></div>
      <div class="times"><span></span><span>${clock(t.duration_ms)}</span></div>
      <div class="deck">${controls(t, true)}
        <button class="dislike" data-action="dislike" title="Remove from your music and skip (D)">${icon('dislike')}<span>Not for me</span></button></div>` :
    `<div class="idle">${connected ? 'Play something on Spotify and it shows up here.' :
      '<button class="primary" data-action="spotify">Connect Spotify ' + icon('external') + '</button>'}</div>`}`
}

export function mini(t) {
  if (!t) return `<div class="mini-idle">${icon('headphones')}<span>Nothing playing. Start Spotify on any device.</span></div>`
  return `<div class="progress"><div></div></div>
    ${cover(t)}<div class="song"><strong>${esc(t.name)}</strong><span>${esc(artists(t))}</span></div>
    ${controls(t)}
    <button class="dislike" data-action="dislike" aria-label="Not for me: remove and skip" title="Not for me (D)">${icon('dislike')}<span>Not for me</span></button>`
}

export function progress(root, t, elapsed) {
  if (!t?.duration_ms) return
  const ms = Math.min(t.duration_ms, t.progress_ms + (t.is_playing ? elapsed : 0))
  const bar = root.querySelector('.progress div')
  if (bar) bar.style.width = 100 * ms / t.duration_ms + '%'
  const time = root.querySelector('.times span')
  if (time) time.textContent = clock(ms)
}

export function rankings(summary, group, expanded) {
  const tracks = group === 'tracks'
  const items = tracks ? summary.top_tracks : summary.top_artists
  return `<div class="row"><h2>On repeat</h2>
      <div class="switch">${['tracks', 'artists'].map(k => `<button data-group="${k}" aria-pressed="${group === k}">${k === 'tracks' ? 'Tracks' : 'Artists'}</button>`).join('')}</div>
    </div>
    ${items.length ? items.slice(0, expanded ? 10 : 5).map((t, i) => `<div class="entry">
      <small>${i + 1}</small>${tracks ? cover(t) : '<span class="avatar">' + esc(Array.from(t.name)[0]) + '</span>'}
      <div class="song"><strong>${esc(t.name)}</strong>${tracks ? '<span>' + esc(t.artists) + '</span>' : ''}</div>
      <span class="count">${number(t.plays)} ${t.plays === 1 ? 'play' : 'plays'}</span>
    </div>`).join('') : empty('Your most played music will appear here.')}
    ${items.length > 5 ? `<button class="text-btn" data-action="expand">${expanded ? 'Show less' : 'Show all ' + items.length}${icon('down')}</button>` : ''}`
}

export const kinds = {
  daily_minutes: ['Daily listening', 'min', 'history', 60],
  weekly_new_artists: ['New artists this week', 'artists', 'artist', 15],
  weekly_new_tracks: ['New tracks this week', 'tracks', 'note', 30],
  weekly_accepted_recs: ['Recommendations accepted this week', 'tracks', 'add', 5],
  weekly_listening_days: ['Listening days this week', 'days', 'calendar', 5],
  max_daily_skip_rate: ['Daily skip limit', '%', 'skip', 20],
}

export function goalList(goals, full) {
  if (!goals.length) return empty('Set a listening target and track your progress here.') +
    '<button data-action="add" class="secondary">' + icon('add') + 'Add goal</button>'
  return goals.slice(0, full ? goals.length : 3).map(g => {
    const [label, unit, symbol] = kinds[g.kind]
    const limit = unit === '%'
    const result = limit ? percent(g.value) + ' of ' + percent(g.target) + ' limit' :
      number(g.value) + ' / ' + number(g.target) + ' ' + unit
    const ratio = limit ? Math.min(1, g.value / g.target) : g.progress
    return `<button class="goal" data-edit="${g.kind}">
      <span class="ring" style="--pct:${ratio * 100}%">${icon(g.met && !limit ? 'check' : symbol)}</span>
      <span class="song"><strong>${label}</strong><span>${result}</span></span>
      ${full ? icon('edit') : '<b>' + (limit ? (g.met ? 'On track' : 'Over') : Math.round(ratio * 100) + '%') + '</b>'}
    </button>`
  }).join('')
}

export function overview(stats, metric, group, expanded) {
  const { summary, daily, streak, minutes } = stats
  const figures = [
    ['play', 'Total plays', number(summary.plays), 'plays'],
    ['artist', 'New artists', number(summary.new_artists), 'new_artists'],
    ['skip', 'Skip rate', percent(summary.skip_rate), 'skip_rate'],
    ['fire', 'Current streak', streak.current + (streak.current === 1 ? ' day' : ' days')],
  ]
  return `<div class="layout">
      <section id="chart">${chart(stats, metric)}</section>
      <section id="rankings">${rankings(summary, group, expanded)}</section>
      <div class="stats">${figures.map(([symbol, title, value, key]) => `<section class="figure">
        <div>${icon(symbol)}${title}</div><strong>${value}</strong>
        ${key ? trend(daily.map(d => d[key]), key) : `<small>Best ${streak.longest}d</small>`}
      </section>`).join('')}</div>
      <section id="patterns">${heatmap(minutes)}</section>
    </div>`
}

export const outcomes = { completed: 'Completed', skipped: 'Skipped', early_skip: 'Early skip', unknown: 'Unrated' }

export function historyRows(plays, timezone) {
  const format = new Intl.DateTimeFormat('en-GB', { timeZone: timezone, day: 'numeric', month: 'short',
    hour: '2-digit', minute: '2-digit' })
  return plays.map(t => {
    // SQLite returns naive UTC timestamps.
    const iso = /Z|[+-]\d\d:\d\d$/.test(t.started_at) ? t.started_at : t.started_at + 'Z'
    return `<div class="entry">${cover(t)}
      <div class="song"><strong>${esc(t.name)}</strong><span>${esc(t.artists)}</span></div>
      <small>${clock(t.played_ms)} / ${clock(t.duration_ms)}</small>
      <span class="outcome ${t.outcome === 'completed' ? 'done' : ''}">${outcomes[t.outcome]}</span>
      <time datetime="${esc(iso)}">${format.format(new Date(iso))}</time>
      ${openTrack(t)}</div>`
  }).join('') || empty('No plays match this filter yet.')
}

// ---------- Tidy up and Library ----------
const plural = (n, word) => number(n) + ' ' + word + (n === 1 ? '' : 's')

export function ago(iso) {
  if (!iso) return 'never'
  const ms = Date.now() - new Date(/Z|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z')
  const minutes = Math.round(ms / 60000)
  if (minutes < 2) return 'just now'
  if (minutes < 60) return minutes + ' min ago'
  const hours = Math.round(minutes / 60)
  if (hours < 24) return plural(hours, 'hour') + ' ago'
  const days = Math.round(hours / 24)
  if (days < 45) return plural(days, 'day') + ' ago'
  const months = Math.round(days / 30)
  return months < 18 ? plural(months, 'month') + ' ago' : plural(Math.round(days / 365), 'year') + ' ago'
}

export function why(t) {
  if (!t.plays) return 'Never played here yet'
  const parts = [`Skipped <b>${t.skips} of ${t.plays}</b> plays`]
  if (t.early_skips) parts.push(`<b>${t.early_skips}</b> in the first 30s`)
  if (t.recent_skip_streak > 1) parts.push(`last <b>${t.recent_skip_streak}</b> in a row`)
  if (t.last_played_at) parts.push('last played ' + ago(t.last_played_at))
  return parts.join(' · ')
}

// One dot per judged play, oldest first; the latest skip streak sits at the end.
export function strip(t) {
  const n = Math.min(t.plays, 16)
  if (!n) return ''
  const early = t.early_skips, late = Math.max(0, t.skips - t.early_skips)
  const tail = []
  let e = early, l = late
  for (let i = 0; i < Math.min(t.recent_skip_streak, n); i++) {
    if (e) { tail.unshift('s-early'); e-- } else if (l) { tail.unshift('s-skip'); l-- }
  }
  const head = []
  const done = Math.max(0, t.plays - t.skips)
  let d = done
  while (head.length + tail.length < n && (d || e || l)) {
    if (d && (head.length % 2 === 0 || !(e || l))) { head.push('s-done'); d-- }
    else if (e) { head.push('s-early'); e-- }
    else if (l) { head.push('s-skip'); l-- }
    else { head.push('s-done'); d-- }
  }
  const dots = [...head, ...tail].slice(-n)
  return `<div class="strip" role="img" aria-label="${t.skips} of ${t.plays} plays skipped, ${t.early_skips} early">
    ${dots.map(k => `<i class="${k}"></i>`).join('')}</div>`
}

export function meter(score, threshold = 0.7) {
  if (score == null) return ''
  return `<div class="meter" role="img" aria-label="Skip score ${score.toFixed(2)}">
    <div class="track"><i style="left:${Math.min(100, score * 100)}%"></i><b style="left:${threshold * 100}%"></b></div>
    <small>Skip score <strong>${score.toFixed(2)}</strong></small></div>`
}

export function tidyCard(t, threshold) {
  return `<article class="card" tabindex="-1" aria-labelledby="card-title" data-id="${esc(t.track_id)}">
    <div class="wash remove">${icon('tidy')}Remove</div><div class="wash keep">${icon('keep')}Keep</div>
    <button class="art-btn" data-action="preview" aria-label="Play ${esc(t.name)}" title="Play this track (Space)">
      ${cover(t)}<span class="play-badge">${icon('playfill')}</span></button>
    <div class="card-body">
      <p class="eyebrow">${t.candidate === false ? 'From your library' : 'You keep skipping this'}</p>
      <h2 id="card-title">${esc(t.name)}</h2>
      <p class="by">${esc(artists(t))}${t.album ? ' · ' + esc(t.album) : ''}</p>
      <p class="why">${why(t)}</p>
      ${strip(t)}
      ${meter(t.score, threshold)}
    </div>
  </article>`
}

export function decisionBar() {
  return `<div class="decide">
    <button class="act remove" data-action="remove" title="Remove (R)">${icon('tidy')}<span>Remove</span><kbd>R</kbd></button>
    <button class="act later" data-action="later" title="Not now (N)">${icon('later')}<span>Not now</span><kbd>N</kbd></button>
    <button class="act keep" data-action="keep" title="Keep (K)">${icon('keep')}<span>Keep</span><kbd>K</kbd></button>
  </div>`
}

export function row(t, { selected = false, selectable = true } = {}) {
  const rate = t.plays ? t.skips / t.plays : null
  return `<div class="trow${selected ? ' selected' : ''}" data-id="${esc(t.track_id)}">
    ${selectable ? `<label class="check" title="Select (X)"><input type="checkbox" data-select="${esc(t.track_id)}" ${selected ? 'checked' : ''} aria-label="Select ${esc(t.name)}"><span></span></label>` : ''}
    <button class="art-btn small" data-play="${esc(t.track_id)}" aria-label="Play ${esc(t.name)}">${cover(t)}<span class="play-badge">${icon('playfill')}</span></button>
    <div class="song"><strong>${esc(t.name)}${t.candidate ? ' <em class="badge bad">skipped a lot</em>' : ''}${t.protected ? ' <em class="badge good" title="Marked Keep">' + icon('shield') + 'kept</em>' : ''}</strong>
      <span>${esc(artists(t))}</span></div>
    <div class="rate" title="${rate == null ? 'No plays yet' : percent(rate) + ' skipped'}">
      ${rate == null ? '<small>no plays</small>' : `<span class="bar"><i style="width:${rate * 100}%"></i></span><small>${percent(rate)} of ${plural(t.plays, 'play')}</small>`}</div>
    <small class="last">${t.last_played_at ? ago(t.last_played_at) : 'not played'}</small>
    <div class="row-actions">
      <button class="ghost keep" data-keep="${esc(t.track_id)}" aria-label="Keep ${esc(t.name)}" title="Keep">${icon('keep')}</button>
      <button class="ghost remove" data-remove="${esc(t.track_id)}" aria-label="Remove ${esc(t.name)}" title="Remove">${icon('tidy')}</button>
    </div>
  </div>`
}

const target = r => r === 'library' ? 'Liked Songs' : 'a playlist'

export function removalGroups(rows) {
  const groups = []
  for (const r of rows) {
    const key = r.track_id + '|' + String(r.removed_at).slice(0, 16)
    const g = groups.find(x => x.key === key)
    if (g) g.rows.push(r)
    else groups.push({ key, rows: [r], ...r })
  }
  if (!groups.length) return empty('Nothing removed yet. Everything you remove shows up here, ready to bring back.')
  return groups.map(g => {
    const open = g.rows.filter(r => !r.restored_at)
    const lists = g.rows.filter(r => r.removed_from !== 'library').length
    const from = [g.rows.some(r => r.removed_from === 'library') ? 'Liked Songs' : '', lists ? plural(lists, 'playlist') : '']
      .filter(Boolean).join(' + ') || target(g.removed_from)
    return `<div class="trow removal${open.length ? '' : ' restored'}">
      ${cover({ image_url: g.image_url, art: null })}
      <div class="song"><strong>${esc(g.name)}</strong><span>${esc(artists(g))}</span></div>
      <span class="chip">${esc(from)}</span>
      <small class="last">${ago(g.removed_at)}</small>
      ${open.length ? `<button class="secondary" data-restore="${open.map(r => r.id).join(',')}">${icon('undo')}Restore</button>` :
        `<span class="badge good">${icon('shield')}Restored · kept</span>`}
    </div>`
  }).join('')
}

export function shortcuts() {
  const keys = [
    ['Anywhere', [['D', 'Not for me: remove what’s playing and skip'], ['Space', 'Play or pause'], ['Shift ←/→', 'Previous or next track'],
      ['1–4', 'Switch pages'], ['/', 'Search your library'], ['U', 'Undo the last change'], ['?', 'This sheet']]],
    ['Tidy up', [['R · Delete · ←', 'Remove'], ['K · →', 'Keep'], ['N · ↓', 'Not now'], ['Space', 'Play this track'],
      ['L', 'Switch card and list view'], ['A', 'Audition: auto-play each card'], ['X', 'Select row in list view']]],
  ]
  return keys.map(([title, list]) => `<h3>${title}</h3><dl class="keys">${list.map(([k, v]) =>
    `<dt>${k.split(' · ').map(x => '<kbd>' + x + '</kbd>').join(' ')}</dt><dd>${v}</dd>`).join('')}</dl>`).join('')
}
