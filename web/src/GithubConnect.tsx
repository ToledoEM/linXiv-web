import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import { ErrorText } from './components'
import type { GithubDeviceCode, GithubStatus, StarsOverview } from './types'

/**
 * Settings → Integrations → GitHub stars: one "Link GitHub account" button. It
 * opens GitHub's page where the user gives the linXiv-web app access, with the
 * short code GitHub asks for already copied; once the user approves there, the
 * card turns "Linked" by itself. A server with its own app secret goes to
 * GitHub's Authorize page instead.
 */
export default function GithubConnect() {
  const [status, setStatus] = useState<GithubStatus | null>(null)
  const [code, setCode] = useState<GithubDeviceCode | null>(null)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [armed, setArmed] = useState(false)
  const timer = useRef<number | null>(null)
  const [overview, setOverview] = useState<StarsOverview | null>(null)
  const [tick, setTick] = useState(0)

  // Import progress: refresh every few seconds while the background job runs.
  useEffect(() => {
    if (!status?.connected) return
    let live = true
    let again: number | undefined
    const load = () => {
      api
        .starsOverview()
        .then((o) => {
          if (!live) return
          setOverview(o)
          if (o.running) again = window.setTimeout(load, 3000)
        })
        .catch(() => undefined)
    }
    load()
    return () => {
      live = false
      window.clearTimeout(again)
    }
  }, [status?.connected, tick])

  const startImport = async () => {
    setError('')
    try {
      await api.startStarsImport()
      setTick((t) => t + 1)
    } catch (err) {
      setError((err as Error).message)
    }
  }

  useEffect(() => {
    // Back from GitHub's Authorize page: say how it went, then drop the parameter.
    const url = new URL(window.location.href)
    const back = url.searchParams.get('github')
    if (back) {
      url.searchParams.delete('github')
      window.history.replaceState(null, '', url.toString())
    }
    api
      .githubStatus()
      .then((st) => {
        setStatus(st)
        if (back === 'linked' && st.connected) setNote(`Linked to ${st.login}.`)
        else if (back === 'denied') setNote('Not linked: access was refused on GitHub.')
        else if (back === 'expired') setNote('Not linked: it took too long. Try again.')
        else if (back) setError('GitHub did not finish the link. Try again.')
      })
      .catch((err) => setError((err as Error).message))
    return () => {
      if (timer.current) window.clearTimeout(timer.current)
    }
  }, [])

  const schedule = (seconds: number) => {
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => void poll(), Math.max(1, seconds) * 1000)
  }

  const poll = async () => {
    try {
      const r = await api.githubPoll()
      setStatus(r.status)
      if (r.state === 'pending') {
        schedule(r.interval ?? 5)
        return
      }
      setCode(null)
      setNote(
        r.state === 'connected'
          ? `Linked to ${r.login}.`
          : r.state === 'denied'
            ? 'Not linked: access was refused on GitHub.'
            : 'Not linked: the code ran out. Try again.',
      )
    } catch (err) {
      setCode(null)
      setError((err as Error).message)
    }
  }

  const link = async () => {
    setError('')
    setNote('')
    setBusy(true)
    // Opened now, during the click: a tab opened after the request is blocked.
    const tab = window.open('', '_blank')
    try {
      const r = await api.githubLink(false)
      if (r.authorize) {
        tab?.close()
        window.location.assign(r.authorize)
        return
      }
      if (r.device) {
        if (tab) {
          tab.opener = null
          tab.location.href = r.device.verification_uri
        }
        setCode(r.device)
        void navigator.clipboard?.writeText(r.device.user_code).catch(() => undefined)
        schedule(r.device.interval)
        return
      }
      tab?.close()
      setError('GitHub did not answer. Try again.')
    } catch (err) {
      tab?.close()
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const unlink = async () => {
    setBusy(true)
    setError('')
    try {
      setStatus(await api.githubDisconnect())
      setNote('Unlinked here. To end the access at GitHub too, revoke linXiv-web at github.com/settings/applications.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
      setArmed(false)
    }
  }

  if (!status) return error ? <ErrorText error={error} /> : <p className="muted small">Loading…</p>

  return (
    <div className="field github-connect">
      <span>GitHub account</span>
      {status.connected ? (
        <div className="actions">
          <span>
            Linked to{' '}
            <a href={`https://github.com/${status.login}`} target="_blank" rel="noreferrer noopener">
              <strong>{status.login}</strong>
            </a>
          </span>
          {armed ? (
            <>
              <button type="button" disabled={busy} onClick={() => setArmed(false)}>
                Undo
              </button>
              <button type="button" className="danger armed" disabled={busy} onClick={() => void unlink()}>
                Unlink
              </button>
            </>
          ) : (
            <button type="button" className="danger" disabled={busy} onClick={() => setArmed(true)}>
              Unlink
            </button>
          )}
        </div>
      ) : null}
      {status.connected ? (
        <div className="actions">
          <button type="button" disabled={!!overview?.running} onClick={() => void startImport()}>
            {overview?.running ? 'Importing…' : 'Import stars and lists'}
          </button>
          <span className="muted small">
            {overview?.running
              ? `Running in the background: ${overview.running.done}/${overview.running.total || '?'}${overview.running.current ? ` (${overview.running.current})` : ''}. You can leave this page.`
              : overview?.last_import
                ? `Last import ${overview.last_import.at.slice(0, 10)}: ${overview.last_import.starred} repositories, ${overview.last_import.lists} lists${overview.last_import.rate_limited ? ', stopped at the GitHub rate limit' : ''}.`
                : 'Runs in the background; you can leave this page.'}
          </span>
        </div>
      ) : code ? (
        <div className="github-code">
          <p>On the GitHub page that opened, paste this code and approve linXiv-web:</p>
          <p className="mono github-user-code">{code.user_code}</p>
          <span className="muted small">
            Already copied. Page not open?{' '}
            <a href={code.verification_uri} target="_blank" rel="noreferrer noopener">
              Open GitHub
            </a>
            . Waiting for GitHub…
          </span>
        </div>
      ) : (
        <div className="actions">
          <button type="button" disabled={busy} onClick={() => void link()}>
            {busy ? 'Opening GitHub…' : 'Link GitHub account'}
          </button>
          <span className="muted small">Opens GitHub to give linXiv-web read access to your stars.</span>
        </div>
      )}
      {note && <span className="muted small">{note}</span>}
      <ErrorText error={error} />
    </div>
  )
}
