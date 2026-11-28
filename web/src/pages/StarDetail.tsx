import { lazy, Suspense, useEffect, useState, type CSSProperties, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, paperPath, starPdfUrl } from '../api'
import { ErrorText } from '../components'
import { useLibrary } from '../library'
import { loadSplit, SPLIT_MAX, SPLIT_MIN, usePaneSplit } from '../paperSplit'
import type { Paper, StarRepo } from '../types'

const PdfReader = lazy(() => import('../PdfReader'))

const date = (iso: string | null) => (iso ? iso.slice(0, 10) : '')

/** Link the repository to a library paper, picked by title, DOI or arXiv id. */
function LinkPaper({ repo, onLinked }: { repo: StarRepo; onLinked: (papers: string[]) => void }) {
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<Paper[]>([])
  const [error, setError] = useState('')
  const search = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    try {
      setHits(await api.papers({ q: q.trim(), limit: 8 }))
    } catch (err) {
      setError((err as Error).message)
    }
  }
  const link = async (sid: string) => {
    try {
      onLinked((await api.linkStarPaper(repo.id, sid)).papers)
      setHits([])
      setQ('')
    } catch (err) {
      setError((err as Error).message)
    }
  }
  return (
    <div className="star-link">
      <form className="repo-add" onSubmit={search}>
        <label>
          Link to a paper
          <input type="search" value={q} placeholder="Title, DOI or arXiv id" onChange={(e) => setQ(e.target.value)} />
        </label>
        <button type="submit" disabled={!q.trim()}>
          Find
        </button>
      </form>
      {hits.length > 0 && (
        <ul className="plain">
          {hits.map((p) => (
            <li key={p.source_id}>
              <button className="link" onClick={() => void link(p.source_id)}>
                Link
              </button>{' '}
              {p.title} <span className="muted small mono">{p.source_id}</span>
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={error} />
    </div>
  )
}

/** A starred repository: its README PDF in the reader, details on the right (paper page layout). */
export default function StarDetail() {
  const { id } = useParams()
  const repoId = Number(id)
  const navigate = useNavigate()
  const library = useLibrary()
  const ro = !library.canWrite
  const [repo, setRepo] = useState<StarRepo | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [pdfFailed, setPdfFailed] = useState(false)
  const [armed, setArmed] = useState(false)
  const [initialSplit] = useState(loadSplit)
  const { startDrag, keyDrag } = usePaneSplit()

  useEffect(() => {
    let live = true
    api
      .star(repoId)
      .then((r) => live && setRepo(r))
      .catch((err) => live && setError((err as Error).message))
    return () => {
      live = false
    }
  }, [repoId])

  if (!repo) return error ? <ErrorText error={error} /> : <p className="muted">Loading…</p>

  const refetch = async () => {
    setBusy(true)
    setError('')
    try {
      setRepo(await api.refetchStarReadme(repo.id))
      setPdfFailed(false)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    try {
      await api.deleteStar(repo.id)
      void navigate('/stars')
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <section className="paper-view" style={{ '--paper-split': `${initialSplit}%` } as CSSProperties}>
      <div className="paper-surface" aria-label="README">
        {repo.has_pdf && !pdfFailed ? (
          <Suspense fallback={<p className="muted center pdf-status">Loading viewer…</p>}>
            <PdfReader
              key={repo.id}
              file={starPdfUrl(repo.id)}
              errorUrl={starPdfUrl(repo.id)}
              sourceId={`star:${repo.id}`}
              version={1}
              annotations={[]}
              onAnnotationsChanged={() => undefined}
              onLoadError={() => setPdfFailed(true)}
              readOnly
            />
          </Suspense>
        ) : (
          <div className="paper-empty">
            <div className="card">
              <span className="paper-empty-title">{pdfFailed ? 'README PDF not found' : 'No README PDF'}</span>
              <p className="muted small">{repo.readme_error ?? 'The README has not been fetched yet.'}</p>
              {!ro && (
                <div className="actions">
                  <button disabled={busy} onClick={() => void refetch()}>
                    {busy ? 'Fetching…' : 'Fetch README again'}
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      <div
        className="paper-split-handle"
        onPointerDown={startDrag}
        onKeyDown={keyDrag}
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize README and details"
        aria-valuemin={SPLIT_MIN}
        aria-valuemax={SPLIT_MAX}
        aria-valuenow={initialSplit}
        tabIndex={0}
        title="Drag or use arrow keys to resize"
      />

      <aside className="paper-rail" aria-label="Repository details">
        <header className="paper-rail-head">
          <div className="paper-rail-top">
            <Link className="paper-back" to="/stars">
              ← GitHub stars
            </Link>
            <span className="mono muted paper-id">{repo.full_name}</span>
          </div>
          <h2 className="paper-rail-title">{repo.full_name.split('/')[1]}</h2>
          <div className="paper-facts">
            <a href={repo.url} target="_blank" rel="noreferrer noopener">
              {repo.url.replace(/^https?:\/\//, '')}
            </a>
            {repo.private && <span className="pill">private</span>}
            {repo.removed_upstream && <span className="pill">unstarred</span>}
          </div>
          <ErrorText error={error} />
        </header>
        <div className="paper-panel">
          {repo.description && (
            <>
              <h3>Description</h3>
              <p className="abstract">{repo.description}</p>
            </>
          )}
          {repo.topics.length > 0 && (
            <p>
              {repo.topics.map((t) => (
                <span key={t} className="pill">
                  {t}
                </span>
              ))}
            </p>
          )}
          <dl className="meta">
            {repo.language && (
              <>
                <dt>Language</dt>
                <dd>{repo.language}</dd>
              </>
            )}
            {repo.stars != null && (
              <>
                <dt>Stars</dt>
                <dd>{repo.stars}</dd>
              </>
            )}
            {repo.license && (
              <>
                <dt>License</dt>
                <dd>{repo.license}</dd>
              </>
            )}
            {repo.homepage && (
              <>
                <dt>Homepage</dt>
                <dd>
                  <a href={repo.homepage} target="_blank" rel="noreferrer noopener">
                    {repo.homepage}
                  </a>
                </dd>
              </>
            )}
            {repo.lists.length > 0 && (
              <>
                <dt>Lists</dt>
                <dd>{repo.lists.map((l) => l.name).join(', ')}</dd>
              </>
            )}
            {repo.starred_at && (
              <>
                <dt>Starred</dt>
                <dd>{date(repo.starred_at)}</dd>
              </>
            )}
            {repo.pushed_at && (
              <>
                <dt>Updated</dt>
                <dd>{date(repo.pushed_at)}</dd>
              </>
            )}
            <dt>Papers</dt>
            <dd>
              {repo.papers?.length ? (
                repo.papers.map((sid) => (
                  <Link key={sid} to={paperPath(sid)} className="mono block">
                    {sid}
                  </Link>
                ))
              ) : (
                <span className="muted">none linked</span>
              )}
            </dd>
          </dl>
          {!ro && (
            <>
              <LinkPaper repo={repo} onLinked={(papers) => setRepo({ ...repo, papers })} />
              <div className="actions">
                {repo.has_pdf && (
                  <button disabled={busy} onClick={() => void refetch()}>
                    {busy ? 'Fetching…' : 'Fetch README again'}
                  </button>
                )}
                {armed ? (
                  <>
                    <button onClick={() => setArmed(false)}>Undo</button>
                    <button className="danger armed" onClick={() => void remove()}>
                      Remove here
                    </button>
                    <span className="muted small">It stays starred on GitHub; the next import brings it back.</span>
                  </>
                ) : (
                  <button className="danger" onClick={() => setArmed(true)}>
                    Remove here
                  </button>
                )}
              </div>
            </>
          )}
        </div>
      </aside>
    </section>
  )
}
