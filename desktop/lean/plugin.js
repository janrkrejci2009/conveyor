// Install: copy this file to desktop-plugins/conveyor-lean/plugin.js in the
// Hermes home folder. It is off by default; enable it in Capabilities > Plugins.
import { host, ROUTES_AREA, SIDEBAR_NAV_AREA, STATUSBAR_AREAS } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'

const name = 'Conveyor Lean'
const path = '/lean'

function renderPage() {
  return jsxs('section', {
    className: 'flex h-full flex-col gap-2 p-3 text-sm',
    children: [
      jsx('h1', { className: 'font-medium', children: name }),
      jsx('p', { children: 'Board: not identified' }),
      jsx('p', { children: 'Indicators: unavailable' })
    ]
  })
}

function renderButton() {
  return jsx('button', {
    type: 'button',
    className: 'px-1.5 text-(--ui-text-tertiary)',
    'aria-label': name,
    onClick: () => host.navigate(path),
    children: 'Lean'
  })
}

export default {
  id: 'conveyor-lean',
  name,
  defaultEnabled: false,
  register(ctx) {
    ctx.register({ id: 'page', area: ROUTES_AREA, data: { path }, render: renderPage })
    ctx.register({ id: 'open', area: STATUSBAR_AREAS.right, render: renderButton })
    ctx.register({ id: 'nav', area: SIDEBAR_NAV_AREA, data: { path, label: name, codicon: 'project' } })
  }
}
