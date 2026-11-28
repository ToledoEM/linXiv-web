// The paper page layout: PDF pane, a draggable splitter, the details rail.
// Shared by the paper page and a starred repository's page.

import { useCallback, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'

// Width of the PDF pane (left of the details rail), per browser.
const SPLIT_KEY = 'lxw.paperPdfSplit'
export const SPLIT_DEFAULT = 68
export const SPLIT_MIN = 25
export const SPLIT_MAX = 75
const SPLIT_STEP = 2

const clampSplit = (pct: number) => Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, Math.round(pct)))

export function loadSplit(): number {
  try {
    const raw = localStorage.getItem(SPLIT_KEY)
    const n = raw ? Number.parseFloat(raw) : NaN
    return Number.isFinite(n) ? clampSplit(n) : SPLIT_DEFAULT
  } catch {
    return SPLIT_DEFAULT
  }
}

function saveSplit(value: string): void {
  try {
    localStorage.setItem(SPLIT_KEY, String(Number.parseFloat(value)))
  } catch {
    // storage unavailable: keep the dragged width for this page view only
  }
}

/** Pointer and keyboard handlers for the splitter between the two panes. */
export function usePaneSplit() {
  // Split width is written straight to the CSS variable while dragging: putting it in
  // React state would re-render (and re-measure the reader) on every pointer move.
  const startDrag = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    const section = e.currentTarget.parentElement
    if (!section) return
    e.preventDefault()
    const handle = e.currentTarget
    const move = (ev: PointerEvent) => {
      const box = section.getBoundingClientRect()
      const left = clampSplit(((ev.clientX - box.left) / box.width) * 100)
      section.style.setProperty('--paper-split', `${left}%`)
      handle.setAttribute('aria-valuenow', String(left))
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      saveSplit(section.style.getPropertyValue('--paper-split'))
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }, [])

  const keyDrag = useCallback((e: ReactKeyboardEvent<HTMLDivElement>) => {
    const section = e.currentTarget.parentElement
    if (!section) return
    const cur = Number.parseFloat(section.style.getPropertyValue('--paper-split')) || SPLIT_DEFAULT
    const next =
      e.key === 'ArrowLeft'
        ? cur - SPLIT_STEP
        : e.key === 'ArrowRight'
          ? cur + SPLIT_STEP
          : e.key === 'Home'
            ? SPLIT_MIN
            : e.key === 'End'
              ? SPLIT_MAX
              : null
    if (next === null) return
    e.preventDefault()
    const value = `${clampSplit(next)}%`
    section.style.setProperty('--paper-split', value)
    e.currentTarget.setAttribute('aria-valuenow', String(clampSplit(next)))
    saveSplit(value)
  }, [])
  return { startDrag, keyDrag }
}
