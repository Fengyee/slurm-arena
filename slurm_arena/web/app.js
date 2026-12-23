'use strict'
const REFRESH_MS = 60_000
const STALE_S = 300
let data = null        // last /api/status response: { now, doc }
let fetchedAt = 0      // Date.now() when it arrived
let fetchError = ''

const $ = id => document.getElementById(id)
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))

function dur(total) {
  if (total == null || total < 0) return '—'
  total = Math.floor(total)
  const d = Math.floor(total / 86400), h = Math.floor(total % 86400 / 3600), m = Math.floor(total % 3600 / 60)
  if (d > 0) return `${d}d ${h}h`
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`
  if (m > 0) return `${m}m`
  return `${total}s`
}
const clock = ms => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
const dayClock = ms => new Date(ms).toLocaleString(document.documentElement.lang, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })

// Seconds since the collector looked at the cluster, by the browser's clock
// corrected with the server's, so a skewed laptop clock can't fake freshness.
function ageNow() {
  if (!data?.doc) return null
  return Math.max(0, (data.now + (Date.now() - fetchedAt) - data.doc.observed) / 1000)
}

// Inline SVG icons: unicode glyphs like ⏸ fall back to emoji or tofu by font.
const ICON = {
  run: '<path d="M3 1.8l7.2 4.2L3 10.2z" fill="currentColor"/>',
  wait: '<path d="M2.8 2h2.2v8H2.8zM7 2h2.2v8H7z" fill="currentColor"/>',
  fail: '<path d="M3 3l6 6M9 3l-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  ok: '<path d="M2.2 6.4l2.6 2.6 5-5.4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
}
const icon = (name, color, label) =>
  `<svg class="ico" viewBox="0 0 12 12" width="12" height="12" style="color:${color}" role="img" aria-label="${label}">${ICON[name]}</svg>`
const STATUS_ICON = {
  RUNNING: ['run', 'var(--good)', 'running'],
  PENDING: ['wait', 'var(--warning)', 'pending'],
}

function renderFresh() {
  const age = ageNow(), el = $('fresh')
  const show = (stale, color, text) => {
    el.className = 'fresh' + (stale ? ' stale' : '')
    el.innerHTML = `<span class="dot" style="background:var(--${color})"></span>${esc(text)}`
  }
  if (fetchError) show(true, 'critical', '⚠ ' + t('unreachable', fetchError))
  else if (age == null) el.textContent = data ? '' : t('loading')
  else if (age > STALE_S) show(true, 'critical', '⚠ ' + t('stale', dur(age)))
  else show(false, 'good', t('updated', dur(age)))
}

function renderTiles(c) {
  const tiles = [
    ['running', 'run', 'var(--good)'], ['pending', 'wait', 'var(--warning)'],
    ['failed', 'fail', 'var(--critical)'], ['completed', 'ok', 'var(--good)'],
  ]
  $('tiles').innerHTML = tiles.map(([key, ic, color]) => `
    <div class="tile${c[key] ? '' : ' zero'}">
      <div class="label">${icon(ic, c[key] ? color : 'var(--muted)', t(key))}${t(key)}</div>
      <div class="value num">${c[key] == null ? '—' : Number(c[key])}</div>
    </div>`).join('')
}

function renderJobs(jobs) {
  if (!jobs.length) { $('jobs').innerHTML = `<div class="empty">${t('no_jobs')}</div>`; return }
  const drift = ageNow() ?? 0  // elapsed keeps ticking between updates
  $('jobs').innerHTML = jobs.map(j => {
    const [ic, color, key] = STATUS_ICON[j.state] || ['wait', 'var(--muted)', '']
    const label = key ? t(key) : j.state
    const gpus = j.gpus ? `<span class="chip mono">${esc(j.gpus)}</span>` : ''
    let side = '', meter = ''
    const meta = [`<span class="mono">${esc(j.id)}</span>`, esc(j.partition)]
    if (j.state === 'RUNNING') {
      const elapsed = j.elapsed == null ? null : j.elapsed + drift
      if (j.node) meta.push(`${t('on')} <span class="mono">${esc(j.node)}</span>`)
      if (j.limit && elapsed != null) {
        const frac = Math.min(1, elapsed / j.limit), left = j.limit - elapsed
        const fill = frac > 0.95 ? 'var(--critical)' : frac > 0.85 ? 'var(--warning)' : 'var(--accent)'
        meter = `<div class="meter"><div class="track"><div class="fill" style="width:${(frac * 100).toFixed(1)}%;background:${fill}"></div></div>
          <span class="num">${dur(elapsed)} / ${dur(j.limit)}</span></div>`
        side = left > 0 ? t('left', dur(left)) : t('at_limit')
      } else {
        side = t('elapsed', dur(elapsed))
      }
    } else {
      meta.push(esc(t('reason', j.reason || '—')))
      if (j.waited != null) side = t('waiting', dur(j.waited + drift))
    }
    return `<div class="job">
      <span class="icon">${icon(ic, color, esc(label))}</span>
      <span class="name">${esc(j.name)} ${gpus}</span>
      <span class="side">${side}</span>
      <span class="meta"><span>${esc(label)}</span>${meta.map(m => `<span>${m}</span>`).join('')}</span>
      ${meter}
    </div>`
  }).join('')
}

// One row per job name: a cron job failing every hour is one problem, not 24.
function groupFails(recent) {
  const groups = new Map()
  for (const j of recent) {  // newest first
    const g = groups.get(j.name)
    if (g) { g.count += 1; g.states.add(j.state) } else groups.set(j.name, { last: j, count: 1, states: new Set([j.state]) })
  }
  return [...groups.values()]
}

function failRow(g) {
  const j = g.last
  const times = g.count > 1 ? `<span class="times num">×${g.count}</span>` : ''
  return `<div class="fail">
    <span>${icon('fail', 'var(--critical)', t('failed'))}</span>
    <span class="name">${esc(j.name)} ${times}
      <span class="state">${t('last')}: <span class="mono">${esc(j.id)}</span> ${esc([...g.states].join('/'))} · ${t('exit')} ${esc(j.exit)}</span></span>
    <span class="when">${dayClock(j.ended * 1000)}</span>
  </div>`
}

function renderFails(failed, total) {
  $('fail-count').textContent = total ? `· ${total}` : ''
  if (total == null) { $('fails').innerHTML = `<div class="empty">${t('no_accounting')}</div>`; return }
  if (!failed.length) { $('fails').innerHTML = `<div class="empty">${t('none')}</div>`; return }
  const groups = groupFails(failed), rest = groups.slice(5)
  const more = rest.length
    ? `<details><summary>${t('more_names', rest.length)}</summary>${rest.map(failRow).join('')}</details>` : ''
  const cut = total > failed.length ? `<div class="empty" style="font-size:12px;padding-top:6px">${t('cut', failed.length, total)}</div>` : ''
  $('fails').innerHTML = groups.slice(0, 5).map(failRow).join('') + more + cut
}

const sparks = new Map() // partition/model -> [{ts, free}]
// A line of no length with round ends: unlike a circle, it stays round when stretched.
const DOT = 'stroke="var(--accent)" stroke-width="7" stroke-linecap="round" vector-effect="non-scaling-stroke"'

function sparkSvg(type, points) {
  if (points.length < 2) return '<span class="nohist">—</span>'
  const W = 132, H = 28, PAD = 3
  const t0 = points[0].ts, t1 = points[points.length - 1].ts
  const max = Math.max(1, ...points.map(p => p.free))
  const x = ts => PAD + (W - 2 * PAD) * (t1 === t0 ? 1 : (ts - t0) / (t1 - t0))
  const y = v => H - PAD - (H - 2 * PAD) * (v / max)
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${x(p.ts).toFixed(1)},${y(p.free).toFixed(1)}`).join('')
  const last = points[points.length - 1]
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" data-type="${esc(type)}" role="img" aria-label="${esc(type)}: ${t('n_free', last.free)}">
    <line class="cross" x1="0" x2="0" y1="0" y2="${H}" stroke="var(--muted)" stroke-width="1" visibility="hidden" vector-effect="non-scaling-stroke"/>
    <path d="${d}" fill="none" stroke="var(--spark)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
    <path class="hover" ${DOT} visibility="hidden"/>
    <path d="M${x(last.ts).toFixed(1)},${y(last.free).toFixed(1)}h0" ${DOT}/>
    <rect width="${W}" height="${H}" fill="transparent"/>
  </svg>`
}

// Models arrive fastest first and stay in that order, so a row never jumps
// around as its free count changes.
function renderPools(pools, trend) {
  sparks.clear()
  for (const [key, free] of Object.entries(trend.free)) {
    sparks.set(key, trend.ts.map((ts, i) => ({ ts: ts * 1000, free: free[i] })).filter(p => p.free != null))
  }
  $('pools').innerHTML = pools.map(p => `<section><h2>${esc(t('pool', p.name))}</h2>
    <div class="gpu-head"><span>${t('type')}</span><span>${t('free_of')}</span><span style="text-align:right">${t('free_total')}</span><span>${t('free_24h')}</span></div>
    ${p.gpus.map(g => gpuRow(g, `${p.name}/${g.model}`)).join('') || `<div class="empty">${t('no_gpus')}</div>`}</section>`).join('')
}

function gpuRow(g, key) {
  const frac = g.total ? g.free / g.total : 0
  return `<div class="gpu${g.free ? '' : ' none'}">
    <span class="type mono">${esc(g.model)}</span>
    <div class="track"><div class="fill" style="width:${(frac * 100).toFixed(1)}%"></div></div>
    <span class="num"><span class="free">${Number(g.free)}</span> / ${Number(g.total)}</span>
    <div class="spark">${sparkSvg(key, sparks.get(key) || [])}</div>
  </div>`
}

function render() {
  for (const el of document.querySelectorAll('[data-t]')) el.textContent = t(el.dataset.t)
  $('lang').textContent = t('other_language')
  renderFresh()
  const doc = data?.doc
  $('banner').innerHTML = data && !doc ? `<div class="banner">${t('no_data')}</div>` : ''
  if (!doc) return
  $('title').textContent = document.title = doc.title
  $('arena-link').hidden = !doc.board
  $('source').hidden = !doc.demo
  $('lock').hidden = !!doc.demo
  if (doc.demo) $('banner').innerHTML = `<div class="banner demo">${t('demo')}</div>`
  renderTiles(doc.counts)
  renderJobs(doc.active)
  renderFails(doc.failed, doc.counts.failed)
  renderPools(doc.pools, doc.trend)
  $('observed').textContent = t('observed', new Date(doc.observed).toLocaleString(document.documentElement.lang))
}

async function load() {
  try {
    const r = await fetch('api/status', { cache: 'no-store', credentials: 'same-origin' })
    if (r.status === 401) { location.reload(); return }
    if (!r.ok) throw new Error(`server ${r.status}`)
    data = await r.json()
    fetchedAt = Date.now()
    if (data.doc?.demo) data.now = data.doc.observed  // a published demo never goes stale
    fetchError = ''
    chooseLanguage(data.doc?.language)
  } catch (err) {
    fetchError = err.message
  }
  render()
}

// Hover: crosshair + value on each sparkline.
const tip = $('tip')
document.addEventListener('pointermove', ev => {
  const svg = ev.target.closest?.('.spark svg')
  document.querySelectorAll('.spark svg').forEach(s => {
    if (s !== svg) { s.querySelector('.cross').setAttribute('visibility', 'hidden'); s.querySelector('.hover').setAttribute('visibility', 'hidden') }
  })
  if (!svg) { tip.style.display = 'none'; return }
  const pts = sparks.get(svg.dataset.type) || []
  if (pts.length < 2) return
  const box = svg.getBoundingClientRect()
  const W = 132, H = 28, PAD = 3
  const fx = (ev.clientX - box.left) / box.width
  const t0 = pts[0].ts, t1 = pts[pts.length - 1].ts
  const want = t0 + (t1 - t0) * Math.min(1, Math.max(0, (fx * W - PAD) / (W - 2 * PAD)))
  let best = pts[0]
  for (const p of pts) if (Math.abs(p.ts - want) < Math.abs(best.ts - want)) best = p
  const max = Math.max(1, ...pts.map(p => p.free))
  const x = PAD + (W - 2 * PAD) * (t1 === t0 ? 1 : (best.ts - t0) / (t1 - t0))
  const yv = H - PAD - (H - 2 * PAD) * (best.free / max)
  const cross = svg.querySelector('.cross'), dot = svg.querySelector('.hover')
  cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.setAttribute('visibility', 'visible')
  dot.setAttribute('d', `M${x},${yv}h0`); dot.setAttribute('visibility', 'visible')
  tip.textContent = `${clock(best.ts)} · ${t('n_free', best.free)}`
  tip.style.display = 'block'
  const left = Math.min(window.innerWidth - tip.offsetWidth - 8, box.left + box.width * (x / W) + 10)
  tip.style.left = `${Math.max(8, left)}px`
  tip.style.top = `${box.top - tip.offsetHeight - 6}px`
})

document.addEventListener('DOMContentLoaded', () => {
const Arena = createArena()  // from arena.js
// Tabs live in the URL hash, so either one can be bookmarked.
function showTab() {
  const arena = location.hash === '#arena'
  $('tab-jobs').hidden = arena
  $('arena').hidden = !arena
  for (const a of document.querySelectorAll('.tabs a')) {
    if (a.hash === (arena ? '#arena' : '#jobs')) a.setAttribute('aria-current', 'page')
    else a.removeAttribute('aria-current')
  }
  if (arena) Arena.show()
  else Arena.hide()
}
addEventListener('hashchange', showTab)
$('theme').addEventListener('click', () => {
  const light = document.documentElement.dataset.theme !== 'light'
  if (light) document.documentElement.dataset.theme = 'light'
  else delete document.documentElement.dataset.theme
  localStorage.setItem('theme', light ? 'light' : 'dark')
})
$('lang').addEventListener('click', () => {
  localStorage.setItem('lang', language === 'zh' ? 'en' : 'zh')
  chooseLanguage()
  render()
  if (!$('arena').hidden) Arena.show()
})
render()
showTab()

load()
// A hidden tab (phone in pocket, background window) stops fetching; it
// catches up the moment it is shown again.
const refresh = () => {
  if (document.hidden) return
  load()
  if (!$('arena').hidden) Arena.refresh()
}
setInterval(refresh, REFRESH_MS)
setInterval(() => { if (!document.hidden) { renderFresh(); if (data?.doc) renderJobs(data.doc.active) } }, 15_000)
document.addEventListener('visibilitychange', refresh)
})
