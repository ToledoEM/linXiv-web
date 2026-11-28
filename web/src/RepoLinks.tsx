import { useEffect, useState } from 'react'
import { api } from './api'
import { ErrorText } from './components'
import { hostLabel, ORIGINS } from './repoLabels'
import type { RepoLink } from './types'

function LinkLabel({ link }: { link: RepoLink }) {
  return (
    <>
      <span className="pill">{hostLabel(link.host)}</span>{' '}
      <a href={link.url} target="_blank" rel="noreferrer noopener" className="mono">
        {link.url.replace(/^https?:\/\//, '')}
      </a>
    </>
  )
}

/**
 * Paper page, under the metadata: "Find repositories" and the links a search
 * found, each waiting for Confirm or Reject. A rejected link turns into Undo in
 * place; older rejected links can be restored from the list below. Confirmed
 * links are metadata: shown in the metadata block, edited in Edit metadata.
 */
export default function RepoLinks({ sourceId, onChanged }: { sourceId: string; onChanged: () => void }) {
  const [links, setLinks] = useState<RepoLink[] | null>(null)
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [searching, setSearching] = useState(false)
  const [note, setNote] = useState<string>()
  // Rejected in this visit: still shown where they were, with Undo.
  const [justRejected, setJustRejected] = useState<Set<number>>(new Set())

  // The paper page keys this component by paper, so state starts fresh per paper.
  useEffect(() => {
    let cancelled = false
    api
      .repoLinks(sourceId)
      .then((r) => !cancelled && setLinks(r.links))
      .catch((e) => !cancelled && setError(String((e as Error).message ?? e)))
    return () => {
      cancelled = true
    }
  }, [sourceId])

  const setStatus = async (link: RepoLink, status: RepoLink['status']) => {
    setBusy(true)
    setError(undefined)
    try {
      const out = await api.updateRepoLink(sourceId, link.id, { status })
      setLinks(out.links)
      setJustRejected((prev) => {
        const next = new Set(prev)
        if (status === 'rejected' && link.status === 'candidate') next.add(link.id)
        else next.delete(link.id)
        return next
      })
      if (status === 'confirmed' || link.status === 'confirmed') onChanged()
    } catch (e) {
      setError(String((e as Error).message ?? e))
    } finally {
      setBusy(false)
    }
  }

  const search = async () => {
    setSearching(true)
    setError(undefined)
    setNote(undefined)
    try {
      const out = await api.findRepoLinks(sourceId)
      setLinks(out.links)
      setNote(out.new ? `${out.new} new link${out.new === 1 ? '' : 's'} to review.` : 'No new links found.')
    } catch (e) {
      setError(String((e as Error).message ?? e))
    } finally {
      setSearching(false)
    }
  }

  const review = (links ?? []).filter((l) => l.status === 'candidate' || justRejected.has(l.id))
  const rejected = (links ?? []).filter((l) => l.status === 'rejected' && !justRejected.has(l.id))

  return (
    <div className="repo-links">
      <div className="actions">
        <button disabled={busy || searching || links === null} onClick={() => void search()}>
          {searching ? 'Searching…' : 'Find repositories'}
        </button>
        <span className="muted small">{note ?? 'Code and data links are edited in Edit metadata.'}</span>
      </div>
      {review.length > 0 && (
        <div className="repo-review">
          <h4>Links to review</h4>
          <ul className="plain">
            {review.map((l) => (
              <li key={l.id}>
                <div>
                  <LinkLabel link={l} /> <span className="muted small">({l.kind})</span>
                </div>
                <div className="muted small">
                  {ORIGINS[l.origin] ?? l.origin}
                  {l.evidence ? `: ${l.evidence}` : ''}
                </div>
                <div className="actions">
                  {justRejected.has(l.id) ? (
                    <>
                      <span className="muted small">Rejected.</span>
                      <button disabled={busy} onClick={() => void setStatus(l, 'candidate')}>
                        Undo
                      </button>
                    </>
                  ) : (
                    <>
                      <button disabled={busy} onClick={() => void setStatus(l, 'confirmed')}>
                        Confirm
                      </button>
                      <button disabled={busy} onClick={() => void setStatus(l, 'rejected')}>
                        Reject
                      </button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      {rejected.length > 0 && (
        <details className="repo-rejected">
          <summary>Rejected ({rejected.length})</summary>
          <p className="muted small">Searches skip these links. Restore one to review it again.</p>
          <ul className="plain">
            {rejected.map((l) => (
              <li key={l.id}>
                <LinkLabel link={l} />{' '}
                <button className="link small" disabled={busy} onClick={() => void setStatus(l, 'candidate')}>
                  Restore
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      <ErrorText error={error} />
    </div>
  )
}

/** Selection bar action (Library, projects): search the selected papers in the background. */
export function FindReposButton({ ids }: { ids: Set<string> }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const run = async () => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await api.startFindRepoLinks([...ids])
      setMessage('Searching in the background; new links appear under “Links to review”.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <button
        onClick={() => void run()}
        disabled={busy || ids.size === 0}
        title="Look for code and data repositories of the selected papers"
      >
        Find repositories
      </button>
      {message && <span className="muted small">{message}</span>}
      {error && <span className="error small">{error}</span>}
    </>
  )
}

/** Settings → Library → Repository links: how many rejected links are hidden, and a reset. */
export function RejectedReset() {
  const [count, setCount] = useState<number | null>(null)
  const [armed, setArmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    api
      .rejectedRepoLinks()
      .then((r) => setCount(r.count))
      .catch((err) => setError((err as Error).message))
  }, [])

  const reset = async () => {
    setBusy(true)
    setError('')
    try {
      const r = await api.resetRejectedRepoLinks()
      setCount(0)
      setMessage(`${r.reset} rejected link${r.reset === 1 ? '' : 's'} reset.`)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
      setArmed(false)
    }
  }

  return (
    <div className="field">
      <span>Rejected links</span>
      <span className="muted small">
        {count === null
          ? 'Counting…'
          : `${count} rejected link${count === 1 ? '' : 's'} hidden from searches in this library.`}{' '}
        A link rejected by mistake can be restored on its paper page, or reset them all here.
      </span>
      <div className="actions">
        {armed ? (
          <>
            <button type="button" disabled={busy} onClick={() => setArmed(false)}>
              Undo
            </button>
            <button type="button" className="danger armed" disabled={busy} onClick={() => void reset()}>
              Reset rejected links
            </button>
            <span className="muted small">Rejected links can be suggested again on the next search.</span>
          </>
        ) : (
          <button type="button" className="danger" disabled={busy || !count} onClick={() => setArmed(true)}>
            Reset rejected links
          </button>
        )}
        {message && <span className="muted small">{message}</span>}
      </div>
      <ErrorText error={error} />
    </div>
  )
}
