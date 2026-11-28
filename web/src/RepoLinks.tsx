import { useEffect, useState, type FormEvent } from 'react'
import { api } from './api'
import { ErrorText } from './components'
import { hostLabel, ORIGINS } from './repoLabels'
import type { RepoKind, RepoLink } from './types'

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
 * Paper page: confirmed code and data links, a form to add one by hand, and a
 * search whose results wait here for Confirm or Reject. A rejected link turns
 * into Undo in place; older rejected links can be restored from the list below.
 */
export default function RepoLinks({ sourceId, readOnly }: { sourceId: string; readOnly: boolean }) {
  const [links, setLinks] = useState<RepoLink[] | null>(null)
  const [error, setError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [searching, setSearching] = useState(false)
  const [note, setNote] = useState<string>()
  const [url, setUrl] = useState('')
  const [kind, setKind] = useState<RepoKind | ''>('')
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

  const act = async (work: () => Promise<{ links: RepoLink[] }>) => {
    setBusy(true)
    setError(undefined)
    try {
      setLinks((await work()).links)
    } catch (e) {
      setError(String((e as Error).message ?? e))
    } finally {
      setBusy(false)
    }
  }

  const setStatus = (link: RepoLink, status: RepoLink['status']) =>
    act(async () => {
      const out = await api.updateRepoLink(sourceId, link.id, { status })
      setJustRejected((prev) => {
        const next = new Set(prev)
        if (status === 'rejected' && link.status === 'candidate') next.add(link.id)
        else next.delete(link.id)
        return next
      })
      return out
    })

  const add = (e: FormEvent) => {
    e.preventDefault()
    const value = url.trim()
    if (!value) return
    void act(async () => {
      const out = await api.addRepoLink(sourceId, value, kind || undefined)
      setUrl('')
      setKind('')
      return out
    })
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

  if (links === null) return error ? <ErrorText error={error} /> : <p className="muted small">Loading…</p>

  const confirmed = links.filter((l) => l.status === 'confirmed')
  const review = links.filter((l) => l.status === 'candidate' || justRejected.has(l.id))
  const rejected = links.filter((l) => l.status === 'rejected' && !justRejected.has(l.id))

  return (
    <div className="repo-links">
      {confirmed.length === 0 && <p className="muted small">No code or data repository linked.</p>}
      {(['code', 'data'] as const).map((k) => {
        const rows = confirmed.filter((l) => l.kind === k)
        if (!rows.length) return null
        return (
          <dl className="meta" key={k}>
            <dt>{k === 'code' ? 'Code' : 'Data'}</dt>
            <dd>
              <ul className="plain">
                {rows.map((l) => (
                  <li key={l.id}>
                    <LinkLabel link={l} />
                    {!readOnly && (
                      <>
                        {' '}
                        <button
                          className="link small"
                          disabled={busy}
                          title={`Mark as ${k === 'code' ? 'data' : 'code'}`}
                          onClick={() =>
                            void act(() =>
                              api.updateRepoLink(sourceId, l.id, {
                                kind: k === 'code' ? 'data' : 'code',
                              }),
                            )
                          }
                        >
                          {k === 'code' ? 'Is data' : 'Is code'}
                        </button>{' '}
                        <button
                          className="link small"
                          disabled={busy}
                          onClick={() => void act(() => api.deleteRepoLink(sourceId, l.id))}
                        >
                          Remove
                        </button>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            </dd>
          </dl>
        )
      })}

      {!readOnly && (
        <>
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

          <div className="actions">
            <button disabled={busy || searching} onClick={() => void search()}>
              {searching ? 'Searching…' : 'Find repositories'}
            </button>
            {note && <span className="muted small">{note}</span>}
          </div>

          <form className="repo-add" onSubmit={add}>
            <label>
              Add a link
              <input
                type="text"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://github.com/owner/repo or 10.5281/zenodo.123"
                maxLength={500}
              />
            </label>
            <label>
              Kind
              <select value={kind} onChange={(e) => setKind(e.target.value as RepoKind | '')}>
                <option value="">Auto</option>
                <option value="code">Code</option>
                <option value="data">Data</option>
              </select>
            </label>
            <button type="submit" disabled={busy || !url.trim()}>
              Add
            </button>
          </form>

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
        </>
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
