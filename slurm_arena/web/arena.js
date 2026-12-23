'use strict'
// The leaderboard tab. Uses $, esc, dur and tip from app.js.
function createArena() {
  const STALE_MS = 30 * 60_000
  const SHOW = 30
  const DAYS = [3, 7, 30, 180, 365]
  const TIER_COLOR = { mythic: 'var(--t5)', legendary: 'var(--t4)', epic: 'var(--t3)', rare: 'var(--t2)', common: 'var(--t1)' }
  // Depth: how many GPUs someone holds on average, so 3 days and a year compare.
  const ZONES = [
    { min: 16, rail: 'var(--hot)' }, { min: 8, rail: 'color-mix(in srgb, var(--hot) 50%, var(--deep))' },
    { min: 2, rail: 'var(--deep)' }, { min: 0, rail: 'var(--line)' },
  ]
  const BOARDS = {
    hours: { unit: 'GPU·h', of: r => r.h },
    power: { unit: 'A100·h', of: r => r.w },
    lux: { unit: '× A100', of: r => r.lux },
  }
  // Held by one person per window; the rest are common enough to stay in the sheet.
  const UNIQUE = ['rising', 'spare', 'night', 'phoenix', 'collector', 'nail']
  let doc = null, fetchedAt = 0, loading = false, error = '', expanded = false
  const saved = (() => { try { return JSON.parse(localStorage.getItem('arena')) || {} } catch { return {} } })()
  let days = DAYS.includes(saved.days) ? saved.days : 7
  let board = Object.hasOwn(BOARDS, saved.board ?? '') ? saved.board : 'hours'

  const num = v => v < 100 ? String(+v.toFixed(1)) : Math.round(v).toLocaleString('en-US')
  const score = v => board === 'lux' ? v.toFixed(2) : num(v)
  const win = () => doc.windows.find(w => w.days === days)
  const zoneOf = r => ZONES.find(z => r.h / (24 * days) >= z.min)
  const tierOf = gpu => doc.tiers.find(x => (doc.weights[gpu] ?? 0) >= x.min).name
  const nameOf = r => !doc.aliased && $('ar-mask').checked && r.u !== doc.me ? t('player', r.rank[board] ?? '?') : r.u

  function bar(r, frac) {
    const parts = doc.tiers.map(x => [x.name, 0])
    for (const [g, h] of Object.entries(r.gpus)) {
      parts.find(p => p[0] === tierOf(g))[1] += board === 'power' ? h * doc.weights[g] : h
    }
    const shown = parts.filter(p => p[1] > 0)
    const label = shown.map(([tier, h]) => `${t(tier)} ${num(h)}`).join(', ')
    return `<span class="bar" role="img" aria-label="${label}" style="width:${Math.max(1, frac * 100).toFixed(1)}%">${
      shown.map(([tier, h]) => `<b style="flex:${h.toFixed(2)} 1 0;background:${TIER_COLOR[tier]}"></b>`).join('')}</span>`
  }

  function move(r) {
    if (!win().has_prev) return ''
    const now = r.rank[board], was = r.prev[board]
    if (!was) return `<span class="mv">${t('new')}</span>`
    if (was === now) return `<span class="mv" aria-label="${t('same')}">–</span>`
    return `<span class="mv" aria-label="${t(was > now ? 'up' : 'down', Math.abs(was - now))}">${was > now ? '▲' : '▼'}${Math.abs(was - now)}</span>`
  }

  const unique = r => r.titles.filter(x => UNIQUE.includes(x))
  const badge = x => `<span class="badge">${t('title_' + x)[0]}</span>`

  function podium(r, i, max) {
    return `<button class="pod p${i + 1}" data-user="${esc(r.u)}">
      <span class="top"><span class="place mono">${i + 1}</span><span class="who mono">${esc(nameOf(r))}</span>${move(r)}</span>
      <span class="score">${score(BOARDS[board].of(r))} <span class="unit">${BOARDS[board].unit}</span></span>
      ${bar(r, BOARDS[board].of(r) / max)}${unique(r).length ? `<span class="badges">${unique(r).slice(0, i ? 1 : 3).map(badge).join('')}</span>` : ''}</button>`
  }

  function row(r, max) {
    const zone = zoneOf(r)
    return `<button class="row${r.u === doc.me ? ' me' : ''}" data-user="${esc(r.u)}"${board === 'hours' ? ` style="--rail:${zone.rail}"` : ''}>
      <span class="rk num">${r.rank[board]}</span>
      <span class="name"><span class="who mono">${esc(nameOf(r))}</span>${move(r)}${unique(r).slice(0, 1).map(badge).join('')}</span>
      <span class="val num">${score(BOARDS[board].of(r))}</span>${bar(r, BOARDS[board].of(r) / max)}</button>`
  }

  function list(rows, max) {
    if (board !== 'hours') return rows.length ? `<div class="list">${rows.map(r => row(r, max)).join('')}</div>` : ''
    return ZONES.map((z, i) => {
      const here = rows.filter(r => zoneOf(r) === z)
      return here.length ? `<div class="zone"><strong>${t('zone' + i)[0]}</strong>${t('zone' + i)[1]}</div>
        <div class="list">${here.map(r => row(r, max)).join('')}</div>` : ''
    }).join('')
  }

  function mine(ranked) {
    const el = $('ar-mine'), w = win(), b = BOARDS[board]
    const r = w.rows.find(x => x.u === doc.me)
    el.hidden = false
    if (!r?.rank[board]) {
      el.dataset.user = r ? r.u : ''
      el.innerHTML = `<span class="line"><span class="rk">${t('unranked')}</span></span><span class="gap">${
        !r ? t('no_usage') : t('lux_min', num(w.lux_min_hours), num(r.h))}</span>`
      return
    }
    const i = ranked.indexOf(r)
    let gap = t('first')
    if (i > 0) {
      const above = b.of(ranked[i - 1]), d = above - b.of(r)
      gap = board === 'lux' ? t('lux_next', above.toFixed(2))
        : t('catch_up', num(Math.max(d, 0.1)), b.unit, i)
    }
    el.dataset.user = r.u
    el.innerHTML = `<span class="line"><span class="rk num">#${r.rank[board]}</span><span class="who mono">${esc(r.u)}</span>${move(r)}
      <span class="val num">${score(b.of(r))} <span class="unit">${b.unit}</span></span></span>
      <span class="gap">${board === 'hours' ? `${t('zone' + ZONES.indexOf(zoneOf(r)))[0]} · ` : ''}${gap}</span>`
  }

  function notes() {
    const rows = Object.entries(doc.weights).map(([g, w]) =>
      `<tr><td class="mono">${esc(g)}</td><td>${t(tierOf(g))}</td><td class="num">${w.toFixed(2)}</td></tr>`).join('')
    $('ar-notes').innerHTML = `<p>${t(doc.aliased ? 'aliased' : 'not_aliased')}</p>${doc.only_me ? `<p>${t('only_me')}</p>` : ''}
      <details><summary>${t('how_power')}</summary><p>${t('how_power_text')}</p>
      ${doc.unrated.length ? `<p>${esc(t('unrated', doc.unrated.join(', ')))}</p>` : ''}
      <table><tr><th>GPU</th><th>${t('tier')}</th><th>${t('factor')}</th></tr>${rows}</table></details>
      <p>${t('not_utilisation')}</p>`
  }

  function render(animate) {
    $('ar-days').innerHTML = DAYS.map(d => `<button data-days="${d}" aria-pressed="${d === days}">${t('d' + d)}</button>`).join('')
    $('ar-boards').innerHTML = Object.keys(BOARDS).map(k => `<button data-board="${k}" aria-pressed="${k === board}">${t(k)}</button>`).join('')
    $('ar-days').setAttribute('aria-label', t('range'))
    $('ar-boards').setAttribute('aria-label', t('board'))
    $('ar-title').textContent = t(board)
    $('ar-sub').textContent = t(board + '_sub')
    if (!doc) {
      $('ar-body').innerHTML = `<div class="banner">${error ? esc(t('board_error', error)) : t(fetchedAt ? 'board_off' : 'loading')}</div>`
      return
    }
    const w = win(), of = BOARDS[board].of
    const ranked = w.rows.filter(r => r.rank[board]).sort((a, b) => a.rank[board] - b.rank[board])
    const total = w.rows.reduce((s, r) => s + r.h, 0)
    $('ar-sum').textContent = t('summary', w.rows.length, num(total), num(total / 24 / days))
    $('ar-when').textContent = t('until', new Date(doc.until).toLocaleString(document.documentElement.lang, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }))
      + (w.covered ? '' : t('partial')) + (error ? ` (${t('board_error', error)})` : '')
    $('ar-mask-label').hidden = doc.aliased
    $('ar-legend').innerHTML = doc.tiers.map(x => `<span><i style="background:${TIER_COLOR[x.name]}"></i>${t(x.name)}</span>`).join('')
    const max = ranked.length ? of(ranked[0]) : 1
    const cut = expanded ? ranked.length : SHOW
    $('ar-body').className = animate ? 'charge' : ''
    $('ar-body').innerHTML = !ranked.length ? `<div class="banner">${t('board_empty')}</div>` : `<div class="podium">${ranked.slice(0, 3).map((r, i) => podium(r, i, max)).join('')}</div>
      ${list(ranked.slice(3, cut), max)}
      ${ranked.length > cut ? `<button class="more" id="ar-more">${t('show_rest', ranked.length - cut)}</button>` : ''}`
    mine(ranked)
    notes()
    if (animate) { const s = $('ar-sign'); s.classList.remove('on'); void s.offsetWidth; s.classList.add('on') }
  }

  function heat(user) {
    const { last_day, days: n, users } = doc.heat
    const series = users[user] || Array(n).fill(0)
    const last = new Date(`${last_day}T12:00:00`)
    const dateAt = i => { const d = new Date(last); d.setDate(d.getDate() - (n - 1 - i)); return d }
    const pad = '<i class="hide"></i>'.repeat(dateAt(0).getDay())
    const level = h => h === 0 ? 0 : 4 - ZONES.findIndex(z => h / 24 >= z.min)
    return `<div class="heat">${pad}${series.map((h, i) => {
      const d = dateAt(i)
      return `<i data-tip="${d.getMonth() + 1}/${d.getDate()} · ${num(h)} GPU·h" style="background:var(--h${level(h)})"></i>`
    }).join('')}</div>
    <div class="scale"><span><i style="background:var(--h0)"></i>0</span><span><i style="background:var(--h1)"></i>${t('heat_under')}</span><span><i style="background:var(--h2)"></i>2–8</span><span><i style="background:var(--h3)"></i>8–16</span><span><i style="background:var(--h4)"></i>${t('heat_over')}</span></div>`
  }

  function open(user) {
    const w = win(), r = w.rows.find(x => x.u === user)
    if (!r) return
    const ranks = Object.keys(BOARDS).map(k => `<div>${t(k)}<b class="num">${r.rank[k] ? '#' + r.rank[k] : '—'}</b></div>`).join('')
    const facts = [['GPU·h', r.h < 0.1 ? '&lt;0.1' : num(r.h)], [t('avg_cards'), num(r.h / 24 / days)], [t('avg_quality'), `${r.lux.toFixed(2)}×`],
      [t('submits'), num(r.submits)], [t('preempted'), num(r.preempted)], [t('longest'), dur(r.longest)]]
      .map(([l, v]) => `<div>${l}<b>${v}</b></div>`).join('')
    const gpus = Object.entries(r.gpus).map(([g, h]) => `<tr><td><span class="mono">${esc(g)}</span></td><td>${t(tierOf(g))}</td>
      <td class="num">${h < 0.1 ? '&lt;0.1' : num(h)}</td><td class="num">${r.h ? (h / r.h * 100).toFixed(h / r.h < 0.1 ? 1 : 0) + '%' : '—'}</td></tr>`).join('')
    const sheet = $('ar-sheet')
    sheet.innerHTML = `<div class="head"><h3 class="mono" id="ar-sheet-name">${esc(nameOf(r))}</h3><button class="x" data-close>${t('close')}</button></div>
      ${r.titles.map(x => `<p class="won">${badge(x)} ${esc(t('title_' + x)[1](r, num, dur))}</p>`).join('')}
      <div class="facts">${ranks}${facts}</div>
      <h4>${t('which_cards', t('d' + days))}</h4>${bar(r, 1)}
      <table style="margin-top:8px"><tr><th>GPU</th><th>${t('tier')}</th><th>GPU·h</th><th>${t('share')}</th></tr>${gpus}</table>
      <h4>${t('heat')}</h4>${heat(r.u)}`
    sheet.showModal()
    sheet.scrollTop = 0
  }

  // Called every minute while the tab is on screen; fetches when the data is old.
  async function load() {
    if (loading || (doc && Date.now() - fetchedAt < STALE_MS)) return
    loading = true
    const before = doc?.generated
    try {
      const res = await fetch('api/leaderboard', { cache: 'no-store', credentials: 'same-origin' })
      if (res.status === 401) { location.reload(); return }
      if (!res.ok) throw new Error(`server ${res.status}`)
      doc = await res.json()
      fetchedAt = Date.now()
      error = ''
    } catch (err) {
      error = err.message
    }
    loading = false
    if (error || !doc || doc.generated !== before) render(!before)
  }

  function choose(change) {
    change()
    expanded = false
    try { localStorage.setItem('arena', JSON.stringify({ days, board })) } catch { /* private mode */ }
    render(true)
  }

  $('arena').addEventListener('click', ev => {
    const el = ev.target.closest('button')
    if (ev.target === $('ar-sheet')) { $('ar-sheet').close(); return }  // the backdrop
    if (!el) return
    if (el.dataset.days) choose(() => { days = +el.dataset.days })
    else if (el.dataset.board) choose(() => { board = el.dataset.board })
    else if (el.id === 'ar-more') { expanded = true; render(false) }
    else if ('close' in el.dataset) $('ar-sheet').close()
    else if (el.dataset.user) open(el.dataset.user)
  })
  $('ar-mask').addEventListener('change', () => { if (doc) render(false) })

  // The tooltip must live inside an open dialog to show above it.
  document.addEventListener('pointermove', ev => {
    const cell = ev.target.closest?.('[data-tip]')
    if (!cell) return
    showTip(cell.dataset.tip, cell.getBoundingClientRect(), $('ar-sheet'))
  })
  $('ar-sheet').addEventListener('close', () => { document.body.append(tip); tip.style.display = 'none' })
  $('ar-sheet').addEventListener('pointerdown', ev => {
    const cell = ev.target.closest('[data-tip]')
    if (cell) showTip(cell.dataset.tip, cell.getBoundingClientRect(), $('ar-sheet'))
  })
  function showTip(text, box, host) {
    if (tip.parentNode !== host) host.append(tip)
    tip.textContent = text
    tip.style.display = 'block'
    tip.style.left = `${Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, box.left + box.width / 2 - tip.offsetWidth / 2))}px`
    tip.style.top = `${box.top - tip.offsetHeight - 6}px`
  }
  return {
    show() { render(false); load() },
    refresh: load,
    hide() { $('ar-sheet').close() },  // a modal left open would block the other tab
  }
}
