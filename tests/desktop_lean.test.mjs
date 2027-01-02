// Acceptance tests for desktop/lean/plugin.js, the Conveyor Lean entry of Hermes Desktop.
// Run: node --test tests/desktop_lean.test.mjs
//
// The app evaluates the file with its two imports rewritten to live modules. This test does the
// same with fakes, records every access outside the contract and expands what the plugin draws.
// It proves the file, not the app: loading, visibility and disposal in Hermes are checked there.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

const PLUGIN = new URL('../desktop/lean/plugin.js', import.meta.url)
const SDK = '@hermes/plugin-sdk'
const JSX = 'react/jsx-runtime'

const violations = []
const navigations = []

function refuse(what) {
  violations.push(what)
  throw new Error(`outside the contract: ${what}`)
}

/** An object that answers only `allowed`; anything else is recorded, then refused. */
function strict(name, allowed) {
  return new Proxy(Object.freeze({ ...allowed }), {
    get: (target, key) => (Object.hasOwn(target, key) ? target[key] : refuse(`${name}.${String(key)}`)),
    has: (_, key) => refuse(`${String(key)} in ${name}`),
    set: (_, key) => refuse(`${name}.${String(key)} = ...`),
    defineProperty: (_, key) => refuse(`define ${name}.${String(key)}`),
    deleteProperty: (_, key) => refuse(`delete ${name}.${String(key)}`),
    ownKeys: () => refuse(`keys of ${name}`)
  })
}

const FORBIDDEN_GLOBALS = [
  'fetch', 'WebSocket', 'XMLHttpRequest', 'EventSource', 'localStorage', 'sessionStorage', 'indexedDB',
  'window', 'document', 'self', 'navigator', 'location', 'history', 'hermesDesktop'
]

for (const name of FORBIDDEN_GLOBALS) {
  Object.defineProperty(globalThis, name, {
    configurable: true,
    get: () => refuse(name),
    set: () => refuse(`${name} = ...`)
  })
}

const SHARED = 'conveyor-lean-test'
globalThis[Symbol.for(SHARED)] = {
  host: strict('host', { navigate: (...args) => void navigations.push(args) })
}

const moduleUrl = source => `data:text/javascript;charset=utf-8,${encodeURIComponent(source).replaceAll("'", '%27')}`

// Only names the real SDK exports. Importing any other name is a link error, as in the app.
const FAKES = {
  [SDK]: moduleUrl(`
    export const host = globalThis[Symbol.for('${SHARED}')].host
    export const ROUTES_AREA = 'routes'
    export const SIDEBAR_NAV_AREA = 'sidebar.nav'
    export const STATUSBAR_AREAS = { left: 'statusBar.left', right: 'statusBar.right' }
    export const cn = (...parts) => parts.filter(Boolean).join(' ')
    export const Codicon = ({ name, size, spinning, ...props }) => ({
      type: 'i', props: { 'aria-hidden': 'true', ...props }
    })
  `),
  [JSX]: moduleUrl(`
    export const Fragment = Symbol.for('react.fragment')
    export const jsx = (type, props) => ({ type, props: props ?? {} })
    export const jsxs = jsx
  `)
}

async function readPlugin() {
  try {
    return await readFile(PLUGIN, 'utf8')
  } catch (error) {
    if (error.code === 'ENOENT') assert.fail('desktop/lean/plugin.js does not exist')
    throw error
  }
}

let loads = 0

/** A fresh evaluation of the file, with the specifier pattern the app itself rewrites. */
async function loadModule() {
  const source = (await readPlugin()).replace(
    /(from\s*|import\s*\(\s*|import\s+)(['"])([^'"]+)\2/g,
    (whole, pre, quote, spec) => (Object.hasOwn(FAKES, spec) ? `${pre}${quote}${FAKES[spec]}${quote}` : whole)
  )
  return import(moduleUrl(`${source}\n// load ${++loads}`))
}

/** Registers `plugin` the way the app does: live contributions, each with its own disposer. */
async function activate(plugin) {
  const live = new Set()
  const disposers = []
  const register = contribution => {
    const entry = { contribution }
    live.add(entry)
    const dispose = () => void live.delete(entry)
    disposers.push(dispose)
    return dispose
  }
  await plugin.register(strict('ctx', { register }))
  return {
    contributions: () => [...live].map(entry => entry.contribution),
    dispose: () => disposers.forEach(dispose => dispose())
  }
}

/** Runs component functions until only host elements ({ tag, props, children }) and text are left. */
function expand(node) {
  if (node === null || node === undefined || typeof node === 'boolean') return []
  if (Array.isArray(node)) return node.flatMap(expand)
  if (['string', 'number', 'bigint'].includes(typeof node)) return [String(node)]
  if (typeof node.type === 'function') return expand(node.type(node.props))
  if (node.type === Symbol.for('react.fragment')) return expand(node.props.children)
  assert.equal(typeof node.type, 'string', 'the plugin drew something React cannot render')
  return [{ tag: node.type, props: node.props, children: expand(node.props.children) }]
}

const elements = nodes => nodes.flatMap(node => (typeof node === 'string' ? [] : [node, ...elements(node.children)]))
const allText = nodes => nodes.map(node => (typeof node === 'string' ? node : allText(node.children))).join('')
const isHidden = ({ props }) => Boolean(props.hidden) || String(props['aria-hidden']) === 'true'
const visibleText = nodes =>
  nodes.map(node => (typeof node === 'string' ? node : isHidden(node) ? '' : visibleText(node.children))).join('')

const SPOKEN = ['title', 'alt', 'label', 'value', 'placeholder', 'aria-label', 'aria-description', 'aria-valuetext', 'aria-valuenow']

function assertNoNumber(nodes, where) {
  const spoken = elements(nodes).flatMap(({ props }) => SPOKEN.map(name => props[name]).filter(value => value != null))
  for (const text of [allText(nodes), ...spoken.map(String)]) {
    assert.doesNotMatch(text, /\p{N}/u, `${where} shows a number, and no indicator exists yet`)
  }
}

function assertInert(nodes, where) {
  for (const { tag, props } of elements(nodes)) {
    for (const name of ['src', 'srcSet', 'href', 'dangerouslySetInnerHTML']) {
      assert.ok(!(name in props), `${where}: <${tag}> uses ${name}`)
    }
  }
}

/** Comments and string contents blanked (same length), so that only real code is searched. */
function codeOnly(source) {
  const out = source.split('')
  const blank = (from, to) => {
    for (let i = from; i < to; i++) if (out[i] !== '\n') out[i] = ' '
  }
  const templates = [] // open `{` count inside each `${`
  const endOfTemplateText = start => {
    let i = start
    while (i < source.length && source[i] !== '`' && !source.startsWith('${', i)) i += source[i] === '\\' ? 2 : 1
    blank(start, Math.min(i, source.length))
    if (source[i] === '`') return i + 1
    templates.push(0)
    return i + 2
  }
  let i = 0
  while (i < source.length) {
    const char = source[i]
    if (source.startsWith('//', i) || source.startsWith('/*', i)) {
      const line = source[i + 1] === '/'
      const found = source.indexOf(line ? '\n' : '*/', i + 2)
      const end = found < 0 ? source.length : found + (line ? 0 : 2)
      blank(i, end)
      i = end
    } else if (char === "'" || char === '"') {
      let end = i + 1
      while (end < source.length && source[end] !== char) end += source[end] === '\\' ? 2 : 1
      blank(i + 1, Math.min(end, source.length))
      i = end + 1
    } else if (char === '`') {
      i = endOfTemplateText(i + 1)
    } else if (char === '}' && templates.length && templates.at(-1) === 0) {
      templates.pop()
      i = endOfTemplateText(i + 1)
    } else {
      if (templates.length && char === '{') templates[templates.length - 1]++
      if (templates.length && char === '}') templates[templates.length - 1]--
      i++
    }
  }
  return out.join('')
}

function importedModules(source) {
  const code = codeOnly(source)
  assert.doesNotMatch(code, /\bexport\b[^;'"`]*\bfrom\s*['"]/, 're-exports from another module are not allowed')
  return [...code.matchAll(/(?<![.\w$])import\b/g)].map(({ index }) => {
    const statement = /^import\b(?:[^'"`();]*\bfrom)?\s*(['"])/.exec(code.slice(index))
    assert.ok(statement, 'only static import statements are allowed (no import() and no import.meta)')
    const start = index + statement[0].length
    return source.slice(start, code.indexOf(statement[1], start))
  })
}

/** One criterion. Accesses outside the contract fail it even when the plugin swallows the error. */
function criterion(name, body) {
  test(name, async () => {
    violations.length = 0
    navigations.length = 0
    await body()
    await new Promise(resolve => setTimeout(resolve, 20)) // work the plugin left for later
    assert.deepEqual(violations, [], 'the plugin reached outside its contract')
  })
}

async function drawn(id) {
  const plugin = (await loadModule()).default
  const contribution = (await activate(plugin)).contributions().find(item => item.id === id)
  assert.ok(contribution, `no contribution with id '${id}'`)
  return { draw: () => expand(contribution.render()) }
}

criterion('1. imports only the plugin SDK and the JSX runtime', async () => {
  const modules = importedModules(await readPlugin())
  assert.deepEqual([...new Set(modules)].sort(), [SDK, JSX])
})

criterion('2. the default export is the plugin, off by default', async () => {
  const plugin = (await loadModule()).default
  assert.ok(plugin, 'the app reads only the default export')
  assert.equal(plugin.id, 'conveyor-lean')
  assert.equal(plugin.name, 'Conveyor Lean')
  assert.equal(plugin.defaultEnabled, false)
  assert.equal(typeof plugin.register, 'function')
})

criterion('3. registers exactly the page, the status bar button and the sidebar row', async () => {
  const contributions = (await activate((await loadModule()).default)).contributions()
  const shape = contributions
    .map(item => ('render' in item ? { ...item, render: typeof item.render } : item))
    .sort((a, b) => (String(a.id) < String(b.id) ? -1 : 1))
  assert.deepEqual(shape, [
    { id: 'nav', area: 'sidebar.nav', data: { path: '/lean', label: 'Conveyor Lean', codicon: 'project' } },
    { id: 'open', area: 'statusBar.right', render: 'function' },
    { id: 'page', area: 'routes', data: { path: '/lean' }, render: 'function' }
  ])
})

criterion('4. the status bar button opens the page, and only when clicked', async () => {
  const { draw } = await drawn('open')
  const nodes = draw()
  const buttons = elements(nodes).filter(({ tag }) => tag === 'button')
  assert.equal(buttons.length, 1, 'exactly one button')
  const [button] = buttons
  assert.equal(button.props.type, 'button')
  assert.ok(!button.props.disabled, 'the button is enabled')
  assert.ok(!isHidden(button), 'the button is not hidden')

  const text = visibleText(button.children).trim()
  assert.match(text, /Lean/, 'the button has visible text, not only an icon')
  assert.match(button.props['aria-label'] || text, /Conveyor Lean/, 'the accessible name says Conveyor Lean')
  assertInert(nodes, 'button')

  assert.deepEqual(navigations, [], 'drawing does not navigate')
  const click = { preventDefault() {}, stopPropagation() {} }
  await button.props.onClick(click)
  assert.deepEqual(navigations, [['/lean']])
  await button.props.onClick(click)
  assert.deepEqual(navigations, [['/lean'], ['/lean']])
})

criterion('5. the page says what is missing and nothing shows a number', async () => {
  const nodes = (await drawn('page')).draw()
  const text = visibleText(nodes).replace(/\s+/g, ' ')
  assert.ok(text.includes('Board: not identified'), `page text: ${text}`)
  assert.ok(text.includes('Indicators: unavailable'), `page text: ${text}`)
  assertNoNumber(nodes, 'the page')
  assertNoNumber((await drawn('open')).draw(), 'the button')
})

criterion('6. loading, registering and drawing touch nothing else', async () => {
  const plugin = (await loadModule()).default
  for (const { render } of (await activate(plugin)).contributions()) {
    if (render) assertInert(expand(render()), 'the plugin')
  }
  assert.deepEqual(navigations, [], 'nothing navigates on its own')
})

criterion('7. turning off and on again leaves one copy of each registration', async () => {
  const plugin = (await loadModule()).default
  const first = await activate(plugin)
  assert.equal(first.contributions().length, 3)
  first.dispose()
  assert.equal(first.contributions().length, 0)

  const second = await activate(plugin) // same module instance: no "already registered" latch
  assert.equal(second.contributions().length, 3)
  assert.equal(first.contributions().length, 0)
  second.dispose()

  const reloaded = await activate((await loadModule()).default)
  assert.equal(reloaded.contributions().length, 3)
})
