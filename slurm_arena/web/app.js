'use strict'
const REFRESH_MS = 60_000
const STALE_S = 300
let data = null        // last /api/status response: { now, doc }
let fetchedAt = 0      // Date.now() when it arrived
let fetchError = ''
let etag = ''

const $ = id => document.getElementById(id)
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))

function dur(total) {
  if (total == null || total < 0) return '—'
  total = Math.floor(total)
  const d = Math.floor(total / 86400), h = Math.floor(total % 86400 / 3600), m = Math.floor(total % 3600 / 60)
  if (d > 0) return h ? `${d}d ${h}h` : `${d}d`
  if (h > 0) return m ? `${h}h ${String(m).padStart(2, '0')}m` : `${h}h`
  if (m > 0) return `${m}m`
  return `${total}s`
}
// Seconds of cluster time -> what a clock says. A published demo is moved to today.
const shift = () => data?.doc?.demo ? Date.now() - nowS() * 1000 : 0
function when(s) {
  const d = new Date(s * 1000 + shift()), today = new Date()
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - today.setHours(0, 0, 0, 0)) / 864e5)
  if (days === 0) return clock(d)
  return days === 1 ? t('tomorrow', clock(d)) : dayClock(d)
}
const lang = () => document.documentElement.lang
const clock = ms => new Date(ms).toLocaleTimeString(lang(), { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const dayClock = ms => new Date(ms).toLocaleString(lang(), { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

// Seconds since the collector looked at the cluster, by the browser's clock
// corrected with the server's, so a skewed laptop clock can't fake freshness.
function ageNow() {
  if (!data?.doc) return null
  return Math.max(0, (data.now + (Date.now() - fetchedAt) - data.doc.observed) / 1000)
}

const nowS = () => data.doc.observed / 1000 + ageNow()

// Inline SVG icons: unicode glyphs like ⏸ fall back to emoji or tofu by font.
const ICON = {
  run: '<path d="M3 1.8l7.2 4.2L3 10.2z" fill="currentColor"/>',
  wait: '<path d="M2.8 2h2.2v8H2.8zM7 2h2.2v8H7z" fill="currentColor"/>',
  fail: '<path d="M3 3l6 6M9 3l-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  ok: '<path d="M2.2 6.4l2.6 2.6 5-5.4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
}
const icon = (name, color, label) =>
  `<svg class="ico" viewBox="0 0 12 12" width="12" height="12" style="color:${color}" role="img" aria-label="${label}">${ICON[name]}</svg>`
function renderFresh() {
  const age = ageNow(), el = $('fresh')
  const show = (stale, color, text) => {
    el.className = 'fresh' + (stale ? ' stale' : '')
    el.innerHTML = `<span class="dot" style="background:var(--${color})"></span>${esc(text)}`
  }
  if (fetchError) show(true, 'critical', '⚠ ' + t('unreachable', fetchError))
  else if (age == null) el.textContent = data ? '' : t('loading')
  else if (age > STALE_S) show(true, 'critical', '⚠ ' + t('stale', dur(age)))
  else show(false, 'good', age < 10 ? t('just_updated') : t('updated', dur(age)))
}

// --- my jobs ---------------------------------------------------------------

const left = j => j.limit && j.elapsed != null ? Math.max(0, j.limit - j.elapsed - ageNow()) : null
const until = j => j.eta ? Math.max(0, j.eta.at - nowS()) : null
// A guess should not look like a measurement: 5 minutes, a quarter, then whole hours.
function rough(s) {
  const step = s < 3600 ? 300 : s < 6 * 3600 ? 900 : 3600
  return Math.max(300, Math.round(s / step) * step)
}
const about = j => until(j) < 60 ? t('any_moment') : `≈ ${dur(rough(until(j)))}`
const around = j => when(Math.round((j.eta.by === 'begin' ? j.eta.at : nowS() + rough(until(j))) / 300) * 300)
const most = j => j.eta?.by !== 'begin' && j.similar?.p90 != null ? Math.max(0, j.similar.p90 - ageNow()) : null
const sure = j => most(j) == null ? '' : ` · ${t('nine_in_ten', dur(Math.ceil(most(j) / 3600) * 3600))}`
const STUCK = ['never', 'held', 'admin']
const running = j => j.state === 'RUNNING'
const waiting = j => j.state === 'PENDING'

function renderNow(doc) {
  const soonest = (jobs, of) => jobs.filter(j => of(j) != null).sort((a, b) => of(a) - of(b))[0]
  const queue = doc.active.filter(waiting), run = doc.active.filter(running)
  const start = soonest(queue.filter(j => !STUCK.includes(j.why)), until), end = soonest(run, left)
  const fact = (label, value, sub, dim) => `<div class="fact${dim ? ' dim' : ''}"><span class="label">${label}</span>
    <b class="num">${value}</b><span class="sub">${sub}</span></div>`
  const stuck = queue.filter(j => STUCK.includes(j.why))
  const count = (key, name, color) => `<span class="${doc.counts[key] ? '' : 'dim'}">${icon(name, doc.counts[key] ? `var(--${color})` : 'var(--muted)', '')}<b class="num">${
    doc.counts[key] == null ? '—' : Number(doc.counts[key])}</b> ${t(key)}</span>`
  $('now').innerHTML = `<section class="now"><div class="facts">
    ${start ? fact(t('next_start'), about(start), `${around(start)}${sure(start)}<br>${esc(start.name)}`)
      : fact(t('next_start'), queue.length ? t('cannot_tell') : '—', queue.length ? '' : t('no_waiting'), true)}
    ${end ? fact(t('next_end'), `≤ ${dur(left(end))}`, `${when(nowS() + left(end))}<br>${esc(end.name)}`)
      : fact(t('next_end'), run.length ? t('no_limit') : '—', run.length ? '' : t('no_running'), true)}
    </div>
    ${stuck.length ? `<p class="stuck">${icon('fail', 'var(--critical)', '')} ${esc(t('stuck', stuck.length, [...new Set(stuck.map(j => j.name))].slice(0, 3).join(', ')))}</p>` : ''}
    <div class="counts">${count('running', 'run', 'accent')}${count('pending', 'wait', 'warning')}<span class="gap"></span>
      <span class="dim">${t('last_day')}</span>${count('failed', 'fail', 'critical')}${count('completed', 'ok', 'good')}</div></section>`
}

// Every job is drawn on one shared time axis, so that they can be compared.
function makeAxis(jobs) {
  const HOUR = 3600
  const ahead = jobs.flatMap(j => running(j) ? [left(j)] : [until(j), j.eta && most(j)]).filter(v => v != null)
  const behind = jobs.map(j => running(j) ? j.elapsed : j.waited).filter(v => v != null)
  const future = Math.min(48 * HOUR, Math.max(2 * HOUR, ...ahead) * 1.06)
  const past = Math.min(future / 2, Math.max(future / 8, ...behind))
  const x = s => Math.min(100, Math.max(0, (s + past) / (past + future) * 100))
  const step = [1, 2, 3, 6, 12, 24].find(h => (past + future) / HOUR / h <= 6.5) * HOUR || 24 * HOUR
  const ticks = [], first = new Date(nowS() * 1000 + shift())
  first.setHours(0, 0, 0, 0)
  const zero = (first - shift()) / 1000 - nowS()
  for (let s = zero - 3 * 86400; s < future; s += step) if (s > -past) ticks.push(s)
  return { x, past, future, ticks }
}

const span = (axis, from, to, cls) =>
  `<i class="${cls}${from < -axis.past ? ' cut' : ''}" style="left:${axis.x(from).toFixed(2)}%;width:${(axis.x(to) - axis.x(from)).toFixed(2)}%"></i>`
const mark = (axis, at, cls) => `<i class="${cls}${at > axis.future ? ' far' : ''}" style="left:${axis.x(at).toFixed(2)}%"></i>`

function lane(axis, j) {
  let parts = ''
  if (running(j)) {
    const rest = left(j), ran = (j.elapsed ?? 0) + ageNow()
    parts = (rest != null ? span(axis, 0, rest, 'rest') : '') + span(axis, -ran, 0, 'ran')
  } else {
    if (j.waited != null) parts += span(axis, -j.waited - ageNow(), 0, 'waited')
    if (j.eta && most(j) != null) parts += span(axis, 0, most(j), 'band')
    if (j.eta) parts += mark(axis, until(j), 'eta')
  }
  return `<span class="lane" aria-hidden="true">${parts}${mark(axis, 0, 'here')}</span>`
}

const splitGpus = j => (j.gpus || '').split(',').filter(Boolean).map(g => { const i = g.lastIndexOf(':'); return [g.slice(0, i), +g.slice(i + 1)] })
const nameOfJob = id => data.doc.active.find(j => j.id === id)?.name ?? id

function evidence(j) {
  const rows = [], add = (key, text) => rows.push(`<dt>${t(key)}</dt><dd>${text}</dd>`)
  const p = j.similar, l = j.line, [need] = splitGpus(j)
  if (j.why === 'never') add('to_do', t(/Time|Wall/.test(j.reason) ? 'fix_time' : /^Depend/.test(j.reason) ? 'fix_dependency' : 'fix_never', dur(j.limit)))
  if (j.why === 'held') add('to_do', esc(t('fix_held', j.id)))
  if (j.eta?.by === 'slurm') add('ev_plan', t('ev_plan_text', when(j.eta.at), dur(until(j))))
  if (j.eta?.by === 'quota') add('ev_quota', esc(t('ev_quota_text', nameOfJob(j.eta.after), when(j.eta.at))))
  if (p) {
    const text = p.p50 != null ? t('ev_similar_text', dur(p.p50), dur(p.p90)) : t('ev_beyond', Math.floor(p.shorter * 100))
    add('ev_similar', `${text} <span class="dim">${t('ev_sample', p.n, t('ev_like_' + p.like))}</span>`)
  }
  const past = j.eta && data.doc.record?.by?.[j.eta.by]
  if (past) add('ev_record', howGood(past))
  if (l) {
    const model = l.same != null && need ? esc(need[0]) : ''
    const [n, over] = l.moved || []
    add('ev_line', (l.ahead ? t('ev_line_text', l.ahead, l.same, l.same_gpus, model) : t('place', 0))
      + (n ? ` · ${t(n > 0 ? 'moved_up' : 'moved_down', Math.abs(n), dur(over))}` : ''))
    if (l.room) add('ev_room', t('ev_room_text', model, when(l.room)))
  }
  if (need && ['queue', 'next'].includes(j.why)) {
    const each = need[1] / (j.nodes || 1)
    const pool = data.doc.pools.find(p => j.partition.split(',').includes(p.name))?.gpus || []
    const mine = pool.find(g => g.model === need[0])
    const fits = g => g.free >= need[1] && g.block >= each
    if (mine && mine.free >= need[1] && mine.block < each) add('ev_split', t('ev_split_text', mine.free, esc(need[0]), mine.block, each))
    const swap = pool.filter(g => g.model !== need[0] && !g.hidden && fits(g)).slice(0, 3)
    if (swap.length) add('ev_swap', t('ev_swap_text', swap.map(g => `<span class="mono">${esc(g.model)}</span> × ${g.free}`).join(', ')))
  }
  add('ev_details', [`<span class="mono">${esc(j.id)}</span>`, esc(j.partition), esc(j.reason), j.node && `<span class="mono">${esc(j.node)}</span>`,
    j.nodes && t('ev_nodes', j.nodes), running(j) && j.elapsed != null && t('began', when(nowS() - j.elapsed - ageNow())), j.limit && t('ev_limit', dur(j.limit)), waiting(j) && j.waited != null && t('waited', dur(j.waited + ageNow()))].filter(Boolean).join(' · '))
  return `<dl>${rows.join('')}</dl>`
}

function say(j) {
  if (running(j)) return t('ran', dur(j.elapsed == null ? null : j.elapsed + ageNow()), j.limit && dur(j.limit))
  if (j.line && j.why === 'queue') {
    const n = j.line.moved?.[0]
    return t('place', j.line.ahead) + (n ? ` <span class="num" title="${t(n > 0 ? 'moved_up' : 'moved_down', Math.abs(n), dur(j.line.moved[1]))}">${n > 0 ? '↑' : '↓'}${Math.abs(n)}</span>` : '')
  }
  return t('why_' + (j.why || 'other'))
}

// The one thing you came for, on the right of each row.
function answer(j) {
  if (running(j)) return left(j) == null ? [t('no_limit'), ''] : [`≤ ${dur(left(j))}`, t('ends', when(nowS() + left(j)))]
  if (waiting(j)) {
    if (j.eta) return [about(j), t('starts', around(j)) + sure(j)]
    return [t(j.why === 'admin' ? 'say_held' : STUCK.includes(j.why) || j.why === 'dependency' ? 'say_' + j.why : 'cannot_tell'), '']
  }
  return [esc(j.state), '']
}

const chips = (j, n) => (j.gpus ? `<span class="chip mono">${esc(j.gpus)}</span>` : '') + (n > 1 ? `<span class="chip num">×${n}</span>` : '')
const stateIcon = j => running(j) ? icon('run', 'var(--accent)', t('running')) : STUCK.includes(j.why) ? icon('fail', 'var(--critical)', t('why_' + j.why))
  : icon('wait', waiting(j) ? 'var(--warning)' : 'var(--muted)', t('pending'))

const SHOW = 8            // rows of each kind, before a button shows the rest
let allJobs = false
const opened = new Set()  // rows stay open when the list is drawn again
function jobRow(axis, group) {
  const j = group[0], n = group.length > 1 ? group.length : j.tasks || 1, key = `${group.length > 1 ? 'x' : ''}${j.id}`
  const [value, sub] = answer(j)
  const short = running(j) && left(j) != null && left(j) < 0.05 * j.limit
  const inner = group.length > 1
    ? group.map(k => `<div class="one"><span class="mono">${esc(k.id)}</span><span>${say(k)}</span><span class="num">${answer(k)[0]}</span>${lane(axis, k)}</div>`).join('')
    : evidence(j)
  return `<details class="job${STUCK.includes(j.why) ? ' is-stuck' : ''}" data-key="${esc(key)}"${opened.has(key) ? ' open' : ''}><summary>
    <span class="icon">${stateIcon(j)}</span>
    <span class="name">${esc(j.name)}</span>
    <span class="answer"><b class="num">${value}</b><svg class="more" viewBox="0 0 12 12" width="10" height="10" aria-hidden="true"><path d="M4 2l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
    <span class="say">${chips(j, n)}<span>${j.why === 'dependency' ? '' : say(j)}</span>${short ? `<strong>${t('limit_soon')}</strong>` : ''}
      <span class="sub">${group.length > 1 && running(j) && sub ? t('first_of', when(nowS() + left(j))) : sub}</span></span>
    ${STUCK.includes(j.why) ? '' : lane(axis, j)}</summary>${inner}</details>`
}

function renderJobs(jobs) {
  if (!jobs.length) { $('jobs').innerHTML = `<div class="empty">${t('no_jobs')}</div>`; return }
  // A sweep of forty equal jobs is one thing to a person, so it is one row.
  const groups = new Map()
  for (const j of jobs) {
    const key = [j.state, j.name, j.partition, j.gpus, j.why].join('\n')
    groups.has(key) ? groups.get(key).push(j) : groups.set(key, [j])
  }
  const order = g => STUCK.includes(g[0].why) ? 0 : waiting(g[0]) ? 1 : 2
  const soon = j => (running(j) ? left(j) : until(j)) ?? Infinity
  const rows = [...groups.values()]
  for (const g of rows) g.sort((a, b) => (soon(a) - soon(b)) || 0)
  rows.sort((a, b) => order(a) - order(b) || (soon(a[0]) - soon(b[0])) || 0)
  const axis = makeAxis(jobs)
  const wide = axis.past + axis.future > 86400 * 1.5
  const tick = s => { const d = new Date((nowS() + s) * 1000 + shift()); return wide && d.getHours() === 0 ? `${d.getMonth() + 1}/${d.getDate()}` : clock(d) }
  // Rows are drawn again while people read them: keep their place and their selection.
  const picked = getSelection()
  if (!picked.isCollapsed && $('jobs').contains(picked.anchorNode)) return
  const focused = document.activeElement?.closest('#jobs details')?.dataset.key
  const legend = [[jobs.some(running), 'ran', 'done'], [jobs.some(j => running(j) && j.limit), 'rest', 'left'], [jobs.some(j => j.waited), 'waited', 'waited'],
    [jobs.some(j => j.eta), 'eta', 'eta'], [jobs.some(j => j.eta && most(j) != null), 'band', 'band']]
  const part = (key, list) => {
    if (!list.length) return ''
    const cut = allJobs ? list.length : SHOW, rest = list.slice(cut).reduce((sum, g) => sum + g.length, 0)
    return `<h3>${t(key)}</h3>${list.slice(0, cut).map(g => jobRow(axis, g)).join('')}${rest ? `<button class="fold" data-all>${t('more_jobs', rest)}</button>` : ''}`
  }
  $('jobs').innerHTML = `<div class="key" aria-hidden="true">${legend.filter(l => l[0]).map(l => `<span><i class="${l[1]}"></i>${t('legend_' + l[2])}</span>`).join('')}</div>
    <div class="axis" aria-hidden="true">${axis.ticks.filter(s => Math.abs(axis.x(s) - axis.x(0)) > 11 && axis.x(s) > 4 && axis.x(s) < 95)
    .map(s => `<span style="left:${axis.x(s).toFixed(2)}%">${tick(s)}</span>`).join('')}<span class="is-now" style="left:${axis.x(0).toFixed(2)}%">${t('now')}</span></div>
    ${part('pending', rows.filter(g => !running(g[0])))}${part('running', rows.filter(g => running(g[0])))}`
  if (focused) $('jobs').querySelector(`[data-key="${CSS.escape(focused)}"] summary`)?.focus({ preventScroll: true })
}

// --- were the estimates right? ----------------------------------------------

const offBy = s => s.within == null ? t('rec_late', s.n) : t('rec_within', s.n, dur(Math.max(1, Math.ceil(s.within / 300)) * 300))
const howGood = s => offBy(s) + t('rec_lean', s.later, s.sooner)
const SOURCE = { slurm: 'ev_plan', quota: 'rec_quota', similar: 'ev_similar', room: 'ev_room' }

function renderRecord(doc) {
  const r = doc.record, open = $('record').querySelector('details')?.open
  if (!r || !(r.n || doc.active.some(j => j.eta))) { $('record').innerHTML = ''; return }
  if (!r.by) { $('record').innerHTML = `<p class="record">${t('rec_few', r.n)}</p>`; return }
  const row = (key, text) => `<dt>${t(key)}</dt><dd>${text}</dd>`
  $('record').innerHTML = `<details class="record"${open ? ' open' : ''}><summary>${offBy(r)}</summary><dl>
    ${Object.entries(r.by).map(([by, s]) => row(SOURCE[by], howGood(s))).join('')}
    ${r.band ? row('rec_band', t('rec_band_text', ...r.band)) : ''}
    ${row('rec_lead', dur(rough(r.lead)))}${row('rec_how', t('rec_how_text'))}</dl></details>`
}

// --- failures --------------------------------------------------------------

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
    <span class="when">${dayClock(j.ended * 1000 + shift())}</span>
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
let unfolded = false
function renderPools(doc) {
  sparks.clear()
  for (const [key, free] of Object.entries(doc.trend.free)) {
    sparks.set(key, doc.trend.ts.map((ts, i) => ({ ts: ts * 1000 + shift(), free: free[i] })).filter(p => p.free != null))
  }
  const wanted = new Set(doc.active.filter(waiting).flatMap(j => j.partition.split(',').flatMap(p => splitGpus(j).map(g => `${p}/${g[0]}`))))
  $('pools').innerHTML = doc.pools.map(p => {
    const folded = p.gpus.filter(g => g.hidden), shown = unfolded ? p.gpus : p.gpus.filter(g => !g.hidden)
    return `<section><h2>${esc(t('pool', p.name))}</h2>
      <div class="gpu-head"><span>${t('type')}</span><span>${t('free_total')}</span><span>${t('on_node')}</span><span>${t('usual_wait')}</span><span>${t('free_24h')}</span></div>
      ${shown.map(g => gpuRow(g, `${p.name}/${g.model}`, wanted)).join('') || (folded.length ? '' : `<div class="empty">${t('no_gpus')}</div>`)}
      ${folded.length ? `<button class="fold" data-fold="${esc(p.name)}" aria-expanded="${unfolded}">${unfolded ? t('fold') : `${esc(t('folded', folded.map(g => g.model).join(', ')))} · <u>${t('unfold')}</u>`}</button>` : ''}</section>`
  }).join('')
}

function gpuRow(g, key, wanted) {
  const wait = g.wait == null ? '' : dur(g.wait), block = g.free ? Number(g.block) : ''
  return `<div class="gpu${g.free ? '' : ' none'}">
    <span class="type"><span class="mono">${esc(g.model)}</span>${wanted.has(key) ? ` <span class="chip you">${t('you_wait')}</span>` : ''}</span>
    <span class="num amount"><b>${Number(g.free)}</b> / ${Number(g.total)}</span>
    <span class="num block" data-long="${block && t('one_node', block)}"><span>${block || '—'}</span></span>
    <span class="num wait" data-long="${wait && t('usual', wait)}"><span>${wait || '—'}</span></span>
    <div class="spark">${g.hidden ? '' : sparkSvg(key, sparks.get(key) || [])}</div>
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
  renderNow(doc)
  renderJobs(doc.active)
  renderRecord(doc)
  renderFails(doc.failed, doc.counts.failed)
  renderPools(doc)
  $('observed').textContent = t('observed', new Date(doc.observed + shift()).toLocaleString(document.documentElement.lang))
  $('storage').textContent = doc.storage ? t('storage', (doc.storage.used / 1e6).toFixed(1), Math.round(doc.storage.limit / 1e6)) : ''
}

function receive(answer) {
  data = answer
  fetchedAt = Date.now()
  if (data.doc?.demo) data.now = data.doc.observed  // a published demo never goes stale
  chooseLanguage(data.doc?.language)
}

async function load() {
  try {
    const r = await fetch('api/status', { cache: 'no-store', credentials: 'same-origin', headers: etag ? { 'If-None-Match': etag } : {} })
    if (r.status === 401) { location.reload(); return }
    if (r.status === 304) {  // nothing new: only learn the server's time
      const now = Date.parse(r.headers.get('Date'))
      if (now && !data.doc?.demo) { data.now = now; fetchedAt = Date.now() }
      fetchError = ''
      renderFresh()
      return
    }
    if (!r.ok) throw new Error(`server ${r.status}`)
    receive(await r.json())
    etag = r.headers.get('ETag') || ''
    fetchError = ''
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
// The arena's code is fetched once the first page is on screen, or when it is asked for.
let Arena = null, coming = null
const arena = () => coming ??= new Promise((done, failed) => {
  const script = Object.assign(document.createElement('script'), { src: 'arena.js' })
  script.onload = () => { Arena = createArena(); done() }
  script.onerror = () => { coming = null; failed() }
  document.head.append(script)
})
// Tabs live in the URL hash, so either one can be bookmarked.
function showTab() {
  const show = location.hash === '#arena'
  $('tab-jobs').hidden = show
  $('arena').hidden = !show
  for (const a of document.querySelectorAll('.tabs a')) {
    if (a.hash === (show ? '#arena' : '#jobs')) a.setAttribute('aria-current', 'page')
    else a.removeAttribute('aria-current')
  }
  if (show) arena().then(() => { if (!$('arena').hidden) Arena.show() }, () => {})
  else Arena?.hide()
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
  if (!$('arena').hidden) Arena?.show()
})
$('jobs').addEventListener('click', ev => {
  if (ev.target.closest('[data-all]')) { allJobs = true; renderJobs(data.doc.active) }
})
$('jobs').addEventListener('toggle', ev => {
  const { key } = ev.target.dataset
  if (ev.target.open) opened.add(key)
  else opened.delete(key)
}, true)
$('pools').addEventListener('click', ev => {
  const button = ev.target.closest('[data-fold]')
  if (!button) return
  unfolded = !unfolded
  renderPools(data.doc)
  $('pools').querySelector(`[data-fold="${CSS.escape(button.dataset.fold)}"]`)?.focus({ preventScroll: true })
})
// The server puts the first answer in the page itself.
const first = $('first').textContent
if (first) receive(JSON.parse(first))
render()
showTab()
if (!first) load()
;(window.requestIdleCallback || setTimeout)(() => { if (data?.doc?.board) arena().catch(() => {}) })
// A hidden tab (phone in pocket, background window) stops fetching; it
// catches up the moment it is shown again.
const refresh = () => {
  if (document.hidden) return
  load()
  if ($('arena').hidden) return
  if (Arena) Arena.refresh()
  else showTab() // its script did not load last time
}
setInterval(refresh, REFRESH_MS)
setInterval(() => { if (!document.hidden) { renderFresh(); if (data?.doc) { renderNow(data.doc); renderJobs(data.doc.active) } } }, 15_000)
document.addEventListener('visibilitychange', refresh)
})
