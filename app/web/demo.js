// Sample data stays in this tab. The demo never talks to the tracker.
const catalog = [
  ["Sunset Lover", "Petit Biscuit", "Petit Biscuit"],
  ["Nights", "Frank Ocean", "Blonde"],
  ["The Less I Know The Better", "Tame Impala", "Currents"],
  ["Space Song", "Beach House", "Depression Cherry"],
  ["Midnight City", "M83", "Hurry Up, We're Dreaming"],
  ["Intro", "The xx", "xx"],
  ["Pink + White", "Frank Ocean", "Blonde"],
  ["Apocalypse", "Cigarettes After Sex", "Cigarettes After Sex"],
  ["Eventually", "Tame Impala", "Currents"],
  ["A Moment Apart", "ODESZA", "A Moment Apart"],
].map(([name, artists, album], art) => ({ name, artists, album, art }))

const start = Date.now()
const dateAt = offset => {
  const d = new Date(start)
  d.setDate(d.getDate() - offset)
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-')
}

const days = Array.from({ length: 90 }, (_, i) => {
  const ago = 89 - i
  const minutes = [92, 207, 116, 172, 87, 136, 62][ago] ?? (ago % 16 === 12 ? 0 : 55 + (i * 73) % 147)
  const plays = Math.round(minutes / 3.2)
  const skips = Math.round(plays * ([.17, .08, .14, .09, .18, .07, .19][ago] ?? .14))
  return {
    date: dateAt(ago), minutes, plays, skips, skip_rate: plays ? skips / plays : null,
    new_artists: plays ? 1 + (i * 13) % 6 : 0,
  }
})

export function sampleStats(count) {
  const daily = days.slice(-count)
  const sum = key => daily.reduce((total, d) => total + d[key], 0)
  const plays = sum('plays')
  const minutes = Array.from({ length: 7 }, () => Array(24).fill(0))
  for (const [i, d] of daily.entries()) {
    const row = minutes[(new Date(d.date + 'T12:00').getDay() + 6) % 7]
    const hours = [7 + i % 3, 11 + i % 5, 16 + i % 4, 18 + i % 3, 20 + i % 4]
    hours.forEach((h, j) => { row[h] += d.minutes * [0.2, 0.1, 0.28, 0.24, 0.18][j] })
  }
  const top_tracks = catalog.map((t, i) => ({ ...t, plays: Math.round(plays * (0.067 - i * .006)) }))
  const top_artists = [...new Set(catalog.map(t => t.artists))].map(name => ({
    name, plays: top_tracks.filter(t => t.artists === name).reduce((n, t) => n + t.plays, 0),
  })).sort((a, b) => b.plays - a.plays)
  return {
    daily, minutes, streak: { current: 12, longest: 15 },
    summary: { minutes: sum('minutes'), plays, skip_rate: sum('skips') / plays,
      new_artists: sum('new_artists'), top_tracks, top_artists },
  }
}


const recent = Array.from({ length: 90 }, (_, i) => {
  const skipped = i % 8 === 3
  const duration_ms = 201000 + (i * 13000) % 102000
  return { ...catalog[(i * 7 + 1) % catalog.length], duration_ms,
    started_at: new Date(start - (Math.floor(i / 30) * 1440 + (i % 30 + 1) * 5) * 60000).toISOString(),
    played_ms: skipped ? (i % 3 ? 14000 : 65000) : duration_ms,
    outcome: skipped ? (i % 3 ? 'early_skip' : 'skipped') : 'completed' }
})

export function sampleHistory(outcome) {
  return recent.filter(p => !outcome || p.outcome === outcome)
}

const week = days.slice(-((new Date(start).getDay() + 6) % 7 + 1))
const values = {
  daily_minutes: days.at(-1).minutes, weekly_new_artists: week.reduce((n, d) => n + d.new_artists, 0),
  weekly_new_tracks: 32, weekly_accepted_recs: 3, max_daily_skip_rate: days.at(-1).skip_rate,
  weekly_listening_days: week.length,
}
const targets = { daily_minutes: 120, weekly_new_artists: 20, weekly_listening_days: 5 }

export function setSampleGoal(kind, target) {
  if (target) targets[kind] = target
  else delete targets[kind]
}

export function sampleGoals() {
  return Object.entries(targets).map(([kind, target]) => {
    const value = values[kind]
    const lower = kind === 'max_daily_skip_rate'
    const met = lower ? value <= target : value >= target
    return { kind, target, value, met, progress: lower ? Number(met) : Math.min(1, value / target) }
  })
}

// ---------- Tidy-up demo: a small library that removals, keeps and undo really change ----------
const tidyCatalog = [
  ['Electric Feel', 'MGMT', 'Oracular Spectacular', 9, 7, 5, 3],
  ['Riptide', 'Vance Joy', 'Dream Your Life Away', 8, 6, 4, 4],
  ['Sweater Weather', 'The Neighbourhood', 'I Love You.', 11, 8, 3, 2],
  ['Ho Hey', 'The Lumineers', 'The Lumineers', 6, 5, 5, 5],
  ['Safe and Sound', 'Capital Cities', 'In a Tidal Wave of Mystery', 7, 5, 2, 1],
  ['Little Talks', 'Of Monsters and Men', 'My Head Is an Animal', 5, 4, 3, 2],
  ['Pumped Up Kicks', 'Foster the People', 'Torches', 10, 7, 6, 3],
  ['Home', 'Edward Sharpe & The Magnetic Zeros', 'Up from Below', 4, 3, 2, 3],
]
let nextRemoval = 1
const day = 86400000
const library = [
  ...tidyCatalog.map(([name, artists, album, plays, skips, early, streak], i) => ({
    track_id: 'demo-c' + i, name, artists, album, art: (i * 3 + 2) % 10, duration_ms: 190000 + i * 11000,
    plays, skips, early_skips: early, completions: plays - skips, recent_skip_streak: streak,
    score: Math.min(0.95, +(skips / (plays + 1) + 0.12).toFixed(3)),
    last_played_at: new Date(start - (i + 1) * day * 1.7).toISOString(),
    added_at: new Date(start - (200 + i * 37) * day).toISOString(), protected: false,
  })),
  ...catalog.map((t, i) => ({
    track_id: 'demo-t' + i, ...t, duration_ms: 200000 + i * 9000,
    plays: 30 - i * 2, skips: i % 3, early_skips: i % 2, completions: 30 - i * 2 - (i % 3), recent_skip_streak: 0,
    score: +((i % 3) / (31 - i * 2)).toFixed(3),
    last_played_at: new Date(start - i * day * 0.6).toISOString(),
    added_at: new Date(start - (20 + i * 15) * day).toISOString(), protected: i === 1,
  })),
  ...[['Stale Morning', 'Quiet Harbour'], ['Old Radio', 'Fen Lights'], ['Blue Hour', 'Mossgrown'], ['Paper Boats', 'Low Tide Choir']]
    .map(([name, artists], i) => ({
      track_id: 'demo-s' + i, name, artists, album: artists, art: (i * 4 + 1) % 10, duration_ms: 214000,
      plays: 0, skips: 0, early_skips: 0, completions: 0, recent_skip_streak: 0, score: null, last_played_at: null,
      added_at: new Date(start - (600 + i * 90) * day).toISOString(), protected: false,
    })),
]
const removed = []
const settings = { min_plays: 4, threshold: 0.7 }
const isCandidate = t => t.plays >= settings.min_plays && t.score >= settings.threshold && !t.protected
const view = t => ({ ...t, candidate: isCandidate(t) })
const wait = (ms = 160) => new Promise(resolve => setTimeout(resolve, ms))
let playing = { index: 0, is_playing: true, since: Date.now() - 94000 }

export const demo = {
  async status() { return null },
  async candidates() {
    await wait()
    return library.filter(isCandidate).sort((a, b) => b.score - a.score).map(view)
  },
  async library({ sort = 'skip', q = '', offset = 0, limit = 50 }) {
    await wait()
    const needle = q.trim().toLowerCase()
    let items = library.filter(t => !needle || (t.name + ' ' + t.artists + ' ' + t.album).toLowerCase().includes(needle))
    const by = {
      skip: (a, b) => (b.score ?? -1) - (a.score ?? -1) || b.plays - a.plays,
      recent: (a, b) => (b.last_played_at || '').localeCompare(a.last_played_at || ''),
      added: (a, b) => b.added_at.localeCompare(a.added_at),
      stale: (a, b) => (a.last_played_at || '').localeCompare(b.last_played_at || '') || a.added_at.localeCompare(b.added_at),
    }[sort]
    items = [...items].sort(by)
    return { total: items.length, offset: Number(offset), items: items.slice(Number(offset), Number(offset) + Number(limit)).map(view) }
  },
  async remove(ids, includePlaylists = true) {
    await wait(260)
    return ids.flatMap(id => {
      const i = library.findIndex(t => t.track_id === id)
      if (i < 0) return []
      const [t] = library.splice(i, 1)
      const playlists = includePlaylists && t.plays > 6 ? ['Evening drive'] : []
      const rows = ['library', ...playlists.map(() => 'spotify:playlist:demo')].map(target => ({
        id: nextRemoval++, track: t, track_id: id, name: t.name, artists: t.artists, removed_from: target,
        removed_at: new Date().toISOString(), restored_at: null, score: t.score ?? 0,
      }))
      removed.unshift(...rows)
      return [{ track_id: id, name: t.name, artists: t.artists, removed_from: rows.map(r => r.removed_from),
        playlists, removal_ids: rows.map(r => r.id) }]
    })
  },
  async keep(ids, keep = true) {
    await wait()
    for (const t of library) if (ids.includes(t.track_id)) t.protected = keep
    return { kept: ids.length }
  },
  async restore(ids) {
    await wait(220)
    const restored = []
    for (const r of removed) {
      if (!ids.includes(r.id) || r.restored_at) continue
      r.restored_at = new Date().toISOString()
      restored.push(r.id)
      if (!library.includes(r.track)) library.push(r.track)
      r.track.protected = true
    }
    return { restored }
  },
  async removals() {
    await wait()
    return removed.map(({ track, ...r }) => r)
  },
  async recentSkips() {
    await wait()
    return library.filter(t => t.skips && !t.protected).slice(0, 5).map((t, i) => ({
      ...t, outcome: i % 2 ? 'skipped' : 'early_skip', played_ms: i % 2 ? 64000 : 12000,
      started_at: new Date(Date.now() - (i * 17 + 4) * 60000).toISOString(),
    }))
  },
  now() {
    const t = library[playing.index % library.length]
    if (!t) return null
    const elapsed = playing.is_playing ? Date.now() - playing.since : playing.since
    return { ...t, is_playing: playing.is_playing, progress_ms: elapsed % t.duration_ms, device: 'Demo speaker' }
  },
  async player(action) {
    await wait(80)
    const t = this.now()
    if (action === 'next' || action === 'previous') {
      playing = { index: Math.max(0, playing.index + (action === 'next' ? 1 : -1)), is_playing: true, since: Date.now() }
    } else if (action === 'pause' && playing.is_playing) playing = { ...playing, is_playing: false, since: t?.progress_ms || 0 }
    else if (action === 'play' && !playing.is_playing) playing = { ...playing, is_playing: true, since: Date.now() - playing.since }
    return { ok: true }
  },
  async playTrack(id) {
    await wait(80)
    const index = library.findIndex(t => t.track_id === id)
    if (index >= 0) playing = { index, is_playing: true, since: Date.now() }
    return { ok: true }
  },
  async dislike(includePlaylists = true) {
    const t = this.now()
    if (!t) throw new Error('Nothing is playing right now.')
    const [result] = await this.remove([t.track_id], includePlaylists)
    playing = { index: playing.index % Math.max(1, library.length), is_playing: true, since: Date.now() }
    return { removed: result, skipped: true }
  },
}
