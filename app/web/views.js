import { chart, heatmap, trend, number, percent } from './charts.js'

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
}
export const icon = key => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[key]}"/></svg>`
export const esc = s => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
const clock = ms => Math.floor(ms / 60000) + ':' + String(Math.floor(ms / 1000) % 60).padStart(2, '0')
const empty = text => `<p class="empty">${text}</p>`
const artists = t => Array.isArray(t.artists) ? t.artists.join(', ') : t.artists

function cover(t) {
  const img = t.image_url?.startsWith('https://') ? `<img alt="" src="${esc(t.image_url)}">` : ''
  return `<span class="cover art${t.art ?? ''}">${img || (t.art == null ? icon('note') : '')}</span>`
}

function openTrack(t) {
  const url = t.track_id ? 'track/' + encodeURIComponent(t.track_id) :
    'search/' + encodeURIComponent(t.name + ' ' + artists(t))
  return `<a class="open" href="https://open.spotify.com/${url}" target="_blank" rel="noopener" aria-label="Open in Spotify" title="Open in Spotify">${icon('external')}</a>`
}

export function player(t, connected) {
  const title = !t ? 'Playback' : t.is_playing ? 'Now playing' : 'Paused'
  return `<div class="row"><h2><span class="equalizer ${t?.is_playing ? 'moving' : ''}"><i></i><i></i><i></i><i></i></span>${title}</h2>
      ${t ? openTrack(t) : ''}</div>
    <div class="sleeve" aria-hidden="true"><div class="disc"></div>${cover(t || { art: 0 })}</div>
    ${t ? `<div class="song"><strong>${esc(t.name)}</strong><span>${esc(artists(t))}</span></div>
      <div class="progress"><div></div></div>
      <div class="times"><span></span><span>${clock(t.duration_ms)}</span></div>` :
    `<div class="idle">${connected ? 'Play a track on Spotify to see it here' :
      '<button class="primary" data-action="spotify">Connect Spotify ' + icon('external') + '</button>'}</div>`}`
}

export function progress(root, t, elapsed) {
  if (!t?.duration_ms) return
  const ms = Math.min(t.duration_ms, t.progress_ms + (t.is_playing ? elapsed : 0))
  root.querySelector('.progress div').style.width = 100 * ms / t.duration_ms + '%'
  root.querySelector('.times span').textContent = clock(ms)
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

export function overview(stats, goals, metric, group, expanded) {
  const { summary, daily, streak, minutes } = stats
  const figures = [
    ['play', 'Total plays', number(summary.plays), 'plays'],
    ['artist', 'New artists', number(summary.new_artists), 'new_artists'],
    ['skip', 'Skip rate', percent(summary.skip_rate), 'skip_rate'],
    ['fire', 'Current streak', streak.current + (streak.current === 1 ? ' day' : ' days')],
  ]
  return `<div class="layout">
      <section id="chart">${chart(stats, metric)}</section>
      <section id="player"></section>
      <div class="stats">${figures.map(([symbol, title, value, key]) => `<section class="figure">
        <div>${icon(symbol)}${title}</div><strong>${value}</strong>
        ${key ? trend(daily.map(d => d[key]), key) : `<small>Best ${streak.longest}d</small>`}
      </section>`).join('')}</div>
      <section id="rankings">${rankings(summary, group, expanded)}</section>
      <section class="goals"><div class="row"><h2>Goals</h2><a href="#goals">View all ${icon('arrow')}</a></div>
        ${goalList(goals, false)}</section>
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
