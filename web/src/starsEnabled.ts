// Whether the GitHub stars section is switched on (Settings → Integrations →
// GitHub stars). Read once per page load; Settings dispatches `lxw-stars-enabled`
// when the switch is saved.

import { useEffect, useState } from 'react'
import { api } from './api'

const EVENT = 'lxw-stars-enabled'
let cached: Promise<boolean> | null = null

function load(): Promise<boolean> {
  cached ??= api
    .settings()
    .then((r) => r.settings.web_repos_enabled === true)
    .catch(() => false)
  return cached
}

export function setStarsEnabled(on: boolean): void {
  cached = Promise.resolve(on)
  window.dispatchEvent(new CustomEvent<boolean>(EVENT, { detail: on }))
}

export function useStarsEnabled(): boolean {
  const [on, setOn] = useState(false)
  useEffect(() => {
    let live = true
    void load().then((v) => live && setOn(v))
    const handler = (e: Event) => setOn((e as CustomEvent<boolean>).detail)
    window.addEventListener(EVENT, handler)
    return () => {
      live = false
      window.removeEventListener(EVENT, handler)
    }
  }, [])
  return on
}
