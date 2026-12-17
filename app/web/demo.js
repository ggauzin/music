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

export function samplePlayer() {
  const duration_ms = 237000
  return { ...catalog[0], duration_ms, is_playing: true, progress_ms: (Date.now() - start + 94000) % duration_ms }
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
