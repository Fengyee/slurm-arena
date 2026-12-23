// The cloud dashboard. The cluster POSTs documents here; a browser that holds
// the view key reads them back. Secrets, set by `slurm-arena deploy`:
//   PUSH_KEY  what the collector sends
//   VIEW_KEY  what unlocks the page
const MAX_BYTES = 1_900_000 // a D1 value holds at most 2 MB
const COOKIE = '__Host-arena'

// Keep in step with slurm_arena/server.py.
const HEADERS = {
  'Cache-Control': 'no-store',
  'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
    "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
  'Referrer-Policy': 'no-referrer',
  'X-Content-Type-Options': 'nosniff',
  'X-Robots-Tag': 'noindex',
}

const enc = new TextEncoder()

async function digest(text) {
  const bytes = await crypto.subtle.digest('SHA-256', enc.encode(text))
  return [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, '0')).join('')
}

// Compares digests, so lengths always match and timing reveals nothing.
async function same(given, secret) {
  if (!given || !secret) return false
  const [a, b] = await Promise.all([digest(given), digest(secret)])
  return crypto.subtle.timingSafeEqual(enc.encode(a), enc.encode(b))
}

function reply(body, status = 200, extra = {}) {
  return new Response(body, { status, headers: { ...HEADERS, ...extra } })
}
const json = (text, status = 200) => reply(text, status, { 'Content-Type': 'application/json' })
const KINDS = ['status', 'leaderboard']

async function asset(env, path, status = 200) {
  const file = await env.ASSETS.fetch(new URL(path, 'https://assets.local'))
  if (!file.ok) return reply('not found', 404)
  return reply(file.body, status, { 'Content-Type': file.headers.get('Content-Type') })
}

async function unlock(key, env) {
  if (!(await same(key, env.VIEW_KEY))) return asset(env, '/login', 401)
  // The cookie holds the key's digest, never the key.
  const cookie = `${COOKIE}=${await digest(env.VIEW_KEY)}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax`
  return reply(null, 303, { Location: '/', 'Set-Cookie': cookie })
}

async function mayView(request, env) {
  if (!env.VIEW_KEY) return false
  const cookies = (request.headers.get('Cookie') || '').split(';').map(c => c.trim())
  const given = cookies.find(c => c.startsWith(COOKIE + '='))?.slice(COOKIE.length + 1)
  return same(given, await digest(env.VIEW_KEY))
}

// Documents arrive and stay as base64 of gzipped JSON.
async function data(request, env, kind) {
  const key = (request.headers.get('Authorization') || '').replace(/^Bearer /, '')
  if (!(await same(key, env.PUSH_KEY))) return json('{"error":"unauthorized"}', 401)
  if (kind !== null && !KINDS.includes(kind)) return json('{"error":"unknown document"}', 400)
  if (request.method === 'DELETE') {
    await env.DB.prepare('DELETE FROM documents WHERE kind = ?1 OR ?1 IS NULL').bind(kind).run()
    return json('{"ok":true}')
  }
  if (request.method !== 'POST' || !kind) return json('{"error":"method"}', 405)
  const text = await request.text()
  if (text.length > MAX_BYTES) return json('{"error":"too large"}', 413)
  if (!/^H4sI[\w+/]*=*$/.test(text)) return json('{"error":"not gzip"}', 400)
  await env.DB.prepare('INSERT INTO documents VALUES (?, ?) ON CONFLICT(kind) DO UPDATE SET body = excluded.body')
    .bind(kind, text).run()
  return json('{"ok":true}')
}

async function read(env, kind) {
  const text = await env.DB.prepare('SELECT body FROM documents WHERE kind = ?').bind(kind).first('body')
  if (text === null) return 'null'
  const zipped = new Response(Uint8Array.from(atob(text), c => c.charCodeAt(0))).body
  return new Response(zipped.pipeThrough(new DecompressionStream('gzip'))).text()
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url)
    const path = url.pathname
    if (path === '/api/data') return data(request, env, url.searchParams.get('kind'))
    if (path === '/login' && request.method === 'POST') {
      return unlock(String((await request.formData()).get('key') || ''), env)
    }
    if (request.method !== 'GET') return reply('method', 405)
    if (path === '/' && url.searchParams.has('key')) return unlock(url.searchParams.get('key'), env)
    if (path === '/logout') return reply(null, 303, { Location: '/', 'Set-Cookie': `${COOKIE}=; Path=/; Max-Age=0; Secure` })

    if (!(await mayView(request, env))) return path === '/' ? asset(env, '/login', 401) : reply('unauthorized', 401)
    if (path === '/api/status') return json(`{"now":${Date.now()},"doc":${await read(env, 'status')}}`)
    if (path === '/api/leaderboard') return json(await read(env, 'leaderboard'))
    return asset(env, path)
  },
}
