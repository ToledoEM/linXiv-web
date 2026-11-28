import { useEffect, useState } from 'react'
import { api } from './api'
import { ErrorText } from './components'
import type { ReposOptions, ReposScope } from './types'

/** "Find repositories": which papers each run searches. Saves on change. */
export default function RepoFindOptions() {
  const [opts, setOpts] = useState<ReposOptions | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    api
      .reposOptions()
      .then(setOpts)
      .catch((err) => setError((err as Error).message))
  }, [])

  if (!opts) return error ? <ErrorText error={error} /> : null

  const label: Record<ReposScope, string> = {
    unchecked: 'Papers never searched',
    stale: `Papers never searched, and those last searched over ${opts.stale_days} days ago`,
  }

  const save = async (scope: ReposScope) => {
    setBusy(true)
    setError('')
    try {
      setOpts(await api.setReposOptions(scope))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fill-options small">
      <fieldset>
        <legend>Search</legend>
        {opts.all_scopes.map((s) => (
          <label key={s} className="check">
            <input
              type="radio"
              name="repos-scope"
              checked={opts.scope === s}
              disabled={busy}
              onChange={() => void save(s)}
            />
            {label[s] ?? s}
          </label>
        ))}
      </fieldset>
      <p className="muted">Sources are set per library in Settings → Library → Repository links.</p>
      <ErrorText error={error} />
    </div>
  )
}
