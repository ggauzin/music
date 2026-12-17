const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export const number = n => n.toLocaleString('en-US', { maximumFractionDigits: 1 })
export const percent = n => n == null ? '—' : number(n * 100) + '%'
const duration = n => Math.round(n) < 60 ? Math.round(n) + 'm' :
  Math.floor(Math.round(n) / 60) + 'h ' + (Math.round(n) % 60) + 'm'

// Horizontal tangents at each sample keep the curve inside its neighboring values.
function curve(values, max) {
  const step = 1000 / (values.length - 1)
  const y = n => 200 - 200 * n / max
  let d = 'M0 ' + y(values[0])
  for (let i = 1; i < values.length; i++) {
    const mid = (i - 0.5) * step
    d += ` C${mid} ${y(values[i - 1])} ${mid} ${y(values[i])} ${i * step} ${y(values[i])}`
  }
  return d
}

export function trend(values, id) {
  if (!values.some(v => v > 0) || values.includes(null)) return ''
  const d = curve(values, Math.max(...values) * 1.1)
  return `<svg class="trend" viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
    ${gradient(id)}<path d="${d} V200 H0Z" fill="url(#${id})"/>
    <path d="${d}" class="line" stroke-width="2"/></svg>`
}

function gradient(id) {
  return `<defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1">
    <stop style="stop-color:var(--accent)" stop-opacity=".32"/><stop offset="1" style="stop-color:var(--accent)" stop-opacity="0"/>
  </linearGradient></defs>`
}

export function chart({ daily, summary }, metric) {
  const time = metric === 'minutes'
  const values = daily.map(day => day[metric])
  const total = summary[metric]
  const peak = Math.max(...values)
  const interval = time ? (peak > 120 ? 60 : peak > 20 ? 15 : 5) : (peak > 40 ? 10 : 1)
  const step = Math.max(1, Math.ceil(peak / 4 / interval)) * interval
  const max = step * 4
  const format = time ? duration : number
  const d = curve(values, max)
  const tick = n => time ? (step >= 60 ? n / 60 + 'h' : n + 'm') : n
  const grid = [0, 1, 2, 3, 4].map(i =>
    `<div class="gridline" style="bottom:${i * 25}%"><span>${tick(step * i)}</span></div>`).join('')
  const labels = daily.map((day, i) => {
    const pct = 100 * i / (daily.length - 1)
    const date = new Date(day.date + 'T12:00')
    const name = date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
    const label = daily.length === 7 ? weekdays[(date.getDay() + 6) % 7] : name
    const visible = daily.length === 7 || [0, .25, .5, .75, 1].some(f => Math.round((daily.length - 1) * f) === i)
    return `<div class="day" style="left:${pct}%;bottom:${values[i] * 100 / max}%">
      ${daily.length === 7 ? '<i></i>' : ''}</div>
      ${visible ? `<span class="xlabel" style="left:${pct}%">${label}</span>` : ''}`
  }).join('')
  return `<div class="row">
      <h2>${time ? 'Listening time' : 'Total plays'}</h2>
      <div class="switch">${['minutes', 'plays'].map(k => `<button data-metric="${k}" aria-pressed="${metric === k}">${k === 'minutes' ? 'Time' : 'Plays'}</button>`).join('')}</div>
    </div>
    <div class="total">${format(total)}<span>${format(total / daily.length)} per day</span></div>
    <div class="plot">
      ${grid}
      <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
        ${gradient('area')}<path fill="url(#area)" d="${d} V200 H0Z"/>
        <path class="line" d="${d}" stroke-width="3"/>
      </svg>${labels}
      <div class="cursor" hidden><div class="bubble"></div><i></i></div>
      <input type="range" min="0" max="${daily.length - 1}" aria-label="Inspect daily ${metric}">
    </div>`
}

export function bindChart(root, daily, metric) {
  const plot = root.querySelector('.plot')
  const days = plot.querySelectorAll('.day')
  const cursor = plot.querySelector('.cursor')
  const slider = plot.querySelector('input')
  const peak = daily.reduce((best, d, i) => d[metric] > daily[best][metric] ? i : best, 0)
  function show(i) {
    const day = daily[i]
    const date = new Date(day.date + 'T12:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
    const value = metric === 'minutes' ? duration(day.minutes) : day.plays + ' plays'
    slider.value = i
    slider.setAttribute('aria-valuetext', date + ', ' + value)
    cursor.hidden = false
    cursor.style.left = days[i].style.left
    cursor.style.height = days[i].style.bottom
    const bubble = cursor.firstElementChild
    bubble.textContent = daily.length === 7 ? value : date + ' · ' + value
    const x = cursor.offsetLeft
    const half = bubble.offsetWidth / 2
    bubble.style.marginLeft = Math.min(plot.clientWidth - x - half + 20, Math.max(half - x - 20, 0)) + 'px'
  }
  const reset = () => {
    show(peak)
    if (!daily[peak][metric]) cursor.hidden = true
  }
  reset()
  slider.oninput = slider.onfocus = () => show(Number(slider.value))
  slider.onpointermove = event => {
    if (event.pointerType === 'mouse') show(Math.round(event.offsetX / slider.clientWidth * (days.length - 1)))
  }
  slider.onblur = reset
  slider.onpointerleave = () => { if (!slider.matches(':focus')) reset() }
}

export function heatmap(minutes) {
  const max = Math.max(1, ...minutes.flat())
  const cells = minutes.map((row, i) => `<span>${weekdays[i]}</span>` + row.map((v, h) => {
    const label = `${weekdays[i]} ${String(h).padStart(2, '0')}:00 · ${number(v)} min`
    return `<div data-hour="${label}" style="--level:${Math.sqrt(v / max)}"></div>`
  }).join('')).join('')
  return `<div class="row"><h2>Listening patterns</h2><small id="readout"></small></div>
    <div class="heat" tabindex="0" role="group" aria-label="Minutes by weekday and hour. Use arrow keys to explore.">
      ${cells}<span></span>${Array.from({ length: 24 }, (_, i) => `<span>${i % 3 === 0 ? i + ':00' : ''}</span>`).join('')}
    </div>`
}

export function bindHeatmap(root, timezone) {
  const grid = root.querySelector('.heat')
  const cells = [...grid.querySelectorAll('[data-hour]')]
  const readout = root.querySelector('#readout')
  let index = 0
  function select(cell) {
    cells[index].classList.remove('inspected')
    readout.textContent = cell?.dataset.hour || timezone
    if (!cell) return
    index = cells.indexOf(cell)
    cell.classList.add('inspected')
    grid.setAttribute('aria-label', cell.dataset.hour)
  }
  select()
  grid.onpointerover = grid.onclick = e => select(e.target.closest('[data-hour]'))
  grid.onpointerleave = grid.onblur = () => select()
  grid.onfocus = () => select(cells[index])
  grid.onkeydown = e => {
    const delta = { ArrowRight: 1, ArrowLeft: -1, ArrowUp: -24, ArrowDown: 24 }[e.key]
    if (delta) {
      e.preventDefault()
      select(cells[index + delta] || cells[index])
    }
  }
}
