import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api, starsExportUrl } from '../api'
import { ErrorText, Pager, SortHeader } from '../components'
import { useLibrary } from '../library'
import { useStarsEnabled } from '../starsEnabled'
import { PAGE_SIZES } from '../tableColumns'
import type { StarRepo, StarsOverview } from '../types'

type Sort = 'name' | 'description' | 'language' | 'lists' | 'stars' | 'starred' | 'pushed' | 'readme'
const SORTS: Sort[] = ['name', 'description', 'language', 'lists', 'stars', 'starred', 'pushed', 'readme']
// Server sort orders: name A–Z, the others newest / most first.
// First click on a column: text A–Z, numbers and dates high first (server: repo_store.DEFAULT_DIR).
const FIRST_DIR: Record<Sort, 'asc' | 'desc'> = {
  name: 'asc',
  description: 'asc',
  language: 'asc',
  lists: 'asc',
  stars: 'desc',
  starred: 'desc',
  pushed: 'desc',
  readme: 'desc',
}
const SIZE_KEY = 'lxw.starsPageSize'

const date = (iso: string | null) => (iso ? iso.slice(0, 10) : '')

function loadSize(): number {
  try {
    const n = Number(localStorage.getItem(SIZE_KEY))
    return PAGE_SIZES.includes(n) ? n : 50
  } catch {
    return 50
  }
}

/** Stars page toolbar: add one repository by URL or owner/name. */
function AddRepo({ onAdded }: { onAdded: (repo: StarRepo) => void }) {
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const add = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      onAdded(await api.addStar(url.trim()))
      setUrl('')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className="star-add" onSubmit={add}>
      <input
        type="text"
        value={url}
        aria-label="Add repository"
        placeholder="Add repository: github.com/owner/name"
        onChange={(e) => setUrl(e.target.value)}
      />
      <button type="submit" disabled={busy || !url.trim()}>
        {busy ? 'Adding…' : 'Add'}
      </button>
      {error && <span className="error small">{error}</span>}
    </form>
  )
}

/** GitHub stars: the library's starred repositories, in a table like the Library. */
export default function Stars() {
  const on = useStarsEnabled()
  const library = useLibrary()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const listParam = Number(params.get('list'))
  const list = Number.isInteger(listParam) && listParam > 0 ? listParam : undefined
  const language = params.get('language') ?? ''
  const removed = params.get('removed') === '1'
  const sortParam = params.get('sort') as Sort | null
  const sort: Sort = sortParam && SORTS.includes(sortParam) ? sortParam : 'starred'
  const dirParam = params.get('dir')
  const dir: 'asc' | 'desc' = dirParam === 'asc' || dirParam === 'desc' ? dirParam : FIRST_DIR[sort]
  const sizeParam = Number(params.get('size'))
  const [storedSize, setStoredSize] = useState(loadSize)
  const size = PAGE_SIZES.includes(sizeParam) ? sizeParam : storedSize
  const page = Math.max(1, Math.floor(Number(params.get('page'))) || 1)
  const [draft, setDraft] = useState(q)
  const [rows, setRows] = useState<StarRepo[] | null>(null)
  const [total, setTotal] = useState(0)
  const [overview, setOverview] = useState<StarsOverview | null>(null)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)

  /** Change URL params (null removes one); any change but `page` goes back to page 1. */
  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(window.location.search)
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v)
      else next.delete(k)
    }
    if (!('page' in patch)) next.delete('page')
    setParams(next)
  }

  useEffect(() => {
    if (!on) return
    let live = true
    api
      .stars(
        {
          q: q || undefined,
          list,
          language: language || undefined,
          removed: removed || undefined,
          sort,
          dir,
          limit: size,
          offset: (page - 1) * size,
        },
        (res) => live && setTotal(Number(res.headers.get('X-Total-Count') ?? 0)),
      )
      .then((r) => {
        if (!live) return
        setRows(r)
        setError('')
      })
      .catch((err) => live && setError((err as Error).message))
    return () => {
      live = false
    }
  }, [on, q, list, language, removed, sort, dir, page, size, tick])

  // Import progress: poll every few seconds while a job runs; reload the rows when it ends.
  useEffect(() => {
    if (!on) return
    let live = true
    let timer: number | undefined
    let wasRunning = false
    const load = () => {
      api
        .starsOverview()
        .then((o) => {
          if (!live) return
          setOverview(o)
          if (o.running) {
            wasRunning = true
            timer = window.setTimeout(load, 3000)
          } else if (wasRunning) {
            wasRunning = false
            setTick((t) => t + 1)
          }
        })
        .catch(() => undefined)
    }
    load()
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [on])

  if (!on)
    return (
      <section>
        <h2>GitHub stars</h2>
        <p className="muted">
          This section is off. Switch it on in{' '}
          <Link to="/settings#integrations">Settings → Integrations → GitHub stars</Link>.
        </p>
      </section>
    )

  const last = overview?.last_import
  const running = overview?.running
  const filters = { q: q || undefined, list, language: language || undefined, removed: removed || undefined }
  // Like the Library: click a header to sort by it, click again to reverse.
  const head = (label: string, key: Sort) => (
    <SortHeader
      label={label}
      dir={sort === key ? dir : null}
      onClick={() => {
        const next = sort === key ? (dir === 'asc' ? 'desc' : 'asc') : FIRST_DIR[key]
        update({ sort: key, dir: next })
      }}
    />
  )

  return (
    <section>
      <h2>GitHub stars</h2>
      <p className="muted small library-count">
        {`${total} repositor${total === 1 ? 'y' : 'ies'}`}
        {' · '}
        {running
          ? `importing ${running.done}/${running.total || '?'}${running.current ? ` (${running.current})` : ''}`
          : last
            ? `last import ${date(last.at)}${last.signed_in ? '' : ` (public stars of ${last.username})`}${last.rate_limited ? ', stopped at the GitHub rate limit' : ''}`
            : 'nothing imported yet'}
        {!running && !last && (
          <>
            {' · '}
            <Link to="/settings#integrations">link your GitHub account and import in Settings</Link>
          </>
        )}
      </p>
      <div className="toolbar">
        <form
          className="grow"
          onSubmit={(e) => {
            e.preventDefault()
            update({ q: draft.trim() || null })
          }}
        >
          <input
            type="search"
            value={draft}
            aria-label="Search stars"
            placeholder="Search name, description, topics, README"
            onChange={(e) => setDraft(e.target.value)}
          />
        </form>
        <select aria-label="Star list" value={list ?? ''} onChange={(e) => update({ list: e.target.value || null })}>
          <option value="">All lists</option>
          {overview?.lists.map((l) => (
            <option key={l.id} value={l.id}>
              {l.name}
              {l.is_private ? ' (private)' : ''} · {l.count}
            </option>
          ))}
        </select>
        <select aria-label="Language" value={language} onChange={(e) => update({ language: e.target.value || null })}>
          <option value="">Any language</option>
          {overview?.languages.map((l) => (
            <option key={l} value={l}>
              {l}
            </option>
          ))}
        </select>
        <label className="check">
          <input
            type="checkbox"
            checked={removed}
            onChange={(e) => update({ removed: e.target.checked ? '1' : null })}
          />
          Include unstarred
        </label>
      </div>
      {library.canWrite && (
        <div className="toolbar">
          <AddRepo onAdded={(r) => void navigate(`/stars/${r.id}`)} />
          <a href={starsExportUrl(filters)}>Export CSV</a>
        </div>
      )}
      <ErrorText error={error} />
      {rows && rows.length === 0 && <p className="muted">No repositories match.</p>}
      {rows && rows.length > 0 && (
        <div className="table-wrap">
          <table className="paper-table star-table">
            <thead>
              <tr>
                {head('Name', 'name')}
                {head('Description', 'description')}
                {head('Language', 'language')}
                {head('Lists', 'lists')}
                {head('Stars', 'stars')}
                {head('Starred', 'starred')}
                {head('Updated', 'pushed')}
                {head('README', 'readme')}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={r.removed_upstream ? 'star-removed' : undefined}>
                  <td>
                    <Link to={`/stars/${r.id}`} className="mono">
                      {r.full_name}
                    </Link>
                    {r.private && <span className="pill">private</span>}
                    {r.removed_upstream && <span className="pill">unstarred</span>}
                  </td>
                  <td className="star-desc">{r.description}</td>
                  <td>{r.language}</td>
                  <td>
                    {r.lists.map((l) => (
                      <span key={l.id} className="pill pill-tag">
                        {l.name}
                      </span>
                    ))}
                  </td>
                  <td className="nowrap">{r.stars ?? ''}</td>
                  <td className="nowrap">{date(r.starred_at)}</td>
                  <td className="nowrap">{date(r.pushed_at)}</td>
                  <td>{r.has_pdf ? '✓' : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {total > 0 && (
        <Pager
          page={page}
          size={size}
          total={total}
          onPage={(n) => update({ page: n > 1 ? String(n) : null })}
          onSize={(n) => {
            setStoredSize(n)
            try {
              localStorage.setItem(SIZE_KEY, String(n))
            } catch {
              // storage unavailable: this page view only
            }
            update({ size: String(n) })
          }}
        />
      )}
    </section>
  )
}
