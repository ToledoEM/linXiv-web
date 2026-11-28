import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import AboutSettings, { AboutBasic } from '../AboutSettings'
import ActivityLog from '../ActivityLog'
import AiSettings from '../AiSettings'
import AppLogs from '../AppLogs'
import MaintenanceSettings from '../MaintenanceSettings'
import McpSettings from '../McpSettings'
import MultiUserSettings from '../MultiUserSettings'
import { saveA11y, useA11y } from '../a11y'
import { useAccount } from '../account'
import { setAiEnabled } from '../aiEnabled'
import { api } from '../api'
import Backup from '../Backup'
import DisplayControls from '../DisplayControls'
import { ErrorText } from '../components'
import FeedList from '../FeedList'
import { serializeFeeds } from '../feeds'
import FeedRules from '../FeedRules'
import LoginSettings from '../LoginSettings'
import FullTextIndex from '../FullTextIndex'
import ClipTokenSettings from '../ClipTokenSettings'
import GithubConnect from '../GithubConnect'
import { setStarsEnabled } from '../starsEnabled'
import OrcidBackfill from '../OrcidBackfill'
import PaperTableSettings from '../PaperTableSettings'
import PdfLayout from '../PdfLayout'
import PdfTextIndex from '../PdfTextIndex'
import { RejectedReset } from '../RepoLinks'
import { REPO_SOURCE_LABELS } from '../repoLabels'
import { splitSettingsHash } from '../settingsHash'
import SettingsSubnav from '../SettingsSubnav'
import TagVocabSettings from '../TagVocabSettings'
import { TAG_MODES } from '../tagModes'
import ThemePicker from '../ThemePicker'
import VersionMonitor from '../VersionMonitor'
import { CONTACTS } from '../contacts'
import { parseDisabled, setLookupPrefs } from '../lookupSource'
import { SOURCES } from '../metadataFields'
import { clearHistory, historySize } from '../searchHistory'
import { SHORTCUTS } from '../shortcuts'
import { PAGE_OPTIONS, setSidebarPage, useSidebarPages } from '../sidebarPages'
import type {
  AiKeyName,
  DefaultLookupSource,
  LookupSource,
  NcbiKeyStatus,
  SettingsResponse,
  RepoSource,
  TagMode,
  UserSettings,
} from '../types'
import { REPO_SOURCES } from '../types'
import { setTexEnabled } from '../texStore'
import { formSubmitOnCtrlEnter } from '../submitShortcut'

// Each card saves on its own: only that card's keys go in its PATCH.
type SectionId =
  | 'contacts'
  | 'repos'
  | 'stars'
  | 'ai'
  | 'mcp'
  | 'storage'
  | 'feed'
  | 'display'
  | 'search'
  | 'lookup'
  | 'logs'
  | 'update'
  | 'tags'
const SECTIONS: Record<SectionId, (keyof UserSettings)[]> = {
  contacts: ['ARXIV_MAILTO', 'CROSSREF_MAILTO', 'OPENALEX_MAILTO', 'NCBI_API_KEY'],
  repos: ['web_repo_disabled', 'GITHUB_TOKEN'],
  stars: ['web_repos_enabled', 'web_github_username'],
  update: ['web_update_check'],
  ai: [
    'ai_enabled',
    'genai_provider',
    'genai_model',
    'genai_base_url',
    'GEMINI_API_KEY',
    'OPENAI_API_KEY',
    'ANTHROPIC_API_KEY',
    'GENAI_API_KEY_TAG_GEN',
  ],
  mcp: ['mcp_enabled', 'mcp_profile'],
  storage: ['pdf_save_limit_mb'],
  feed: ['home_feed_url', 'web_feeds', 'rss_cache_retention_days'],
  display: ['tex_rendering_enabled'],
  search: ['search_history_enabled', 'search_history_max'],
  lookup: ['web_lookup_source', 'web_lookup_disabled'],
  logs: ['web_log_level'],
  tags: ['web_tag_mode', 'web_tag_max_new', 'web_tag_freq_weight', 'web_tag_use_pdf'],
}

// Groups mirror the desktop SettingsPage: left nav, one panel at a time, #id deep links.
type GroupId =
  | 'appearance'
  | 'library'
  | 'server'
  | 'ai'
  | 'tags'
  | 'integrations'
  | 'admin'
  | 'shortcuts'
  | 'about'
const GROUPS: { id: GroupId; label: string; icon: string }[] = [
  { id: 'appearance', label: 'Appearance', icon: '◐' },
  { id: 'library', label: 'Library', icon: '▤' },
  { id: 'server', label: 'Server & data', icon: '▥' },
  { id: 'ai', label: 'AI', icon: '✦' },
  { id: 'tags', label: 'Tag vocabulary', icon: '#' },
  { id: 'integrations', label: 'Integrations', icon: '⚇' },
  { id: 'admin', label: 'Server Admin', icon: '⚿' },
  { id: 'shortcuts', label: 'Shortcuts', icon: '⌨' },
  { id: 'about', label: 'About', icon: 'ⓘ' },
]

// Server-wide groups (MCP, accounts): admins only.
const ADMIN_GROUPS: GroupId[] = ['admin']

// `#server` or `#server/backup` (group, then a card in it).
function groupFromHash(hash: string): GroupId | null {
  const id = splitSettingsHash(hash).group
  return GROUPS.find((g) => g.id === id)?.id ?? null
}

export default function Settings() {
  const navigate = useNavigate()
  const { hash, pathname, search } = useLocation()
  const [active, setActive] = useState<GroupId>(() => groupFromHash(hash) ?? GROUPS[0].id)
  const [saved, setSaved] = useState<UserSettings | null>(null)
  const [draft, setDraft] = useState<UserSettings | null>(null)
  const [envOverrides, setEnvOverrides] = useState<string[]>([])
  const [ncbi, setNcbi] = useState<NcbiKeyStatus | null>(null)
  const [aiKeys, setAiKeys] = useState<Record<AiKeyName, NcbiKeyStatus> | null>(null)
  const [githubToken, setGithubToken] = useState<NcbiKeyStatus | null>(null)
  const [storageMb, setStorageMb] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [status, setStatus] = useState<Partial<Record<SectionId, string>>>({})
  const [errors, setErrors] = useState<Partial<Record<SectionId, string>>>({})
  const [busy, setBusy] = useState<SectionId | null>(null)
  const [historyCount, setHistoryCount] = useState(historySize)
  const pages = useSidebarPages()
  const a11y = useA11y()
  const admin = useAccount().role === 'admin'
  const groups = GROUPS.filter((g) => admin || !ADMIN_GROUPS.includes(g.id))
  // A hidden group (#admin as a user) falls back to the first one.
  const shown = groups.some((g) => g.id === active) ? active : groups[0].id
  const panelRef = useRef<HTMLDivElement>(null)
  const hashSection = groupFromHash(hash) === shown ? splitSettingsHash(hash).section : null

  // A hash arriving while mounted (link to /settings#ai) switches the group.
  useEffect(() => {
    const id = groupFromHash(hash)
    if (id !== null) setActive(id)
  }, [hash])

  useEffect(() => {
    api
      .settings()
      .then((r) => {
        setSaved(r.settings)
        setDraft(r.settings)
        setEnvOverrides(r.env_overrides)
        setNcbi(r.ncbi_api_key)
        setAiKeys(r.ai_keys)
        setGithubToken(r.github_token ?? null)
      })
      .catch((err) => setError((err as Error).message))
    api
      .storage()
      .then((s) => setStorageMb(s.storage_mb))
      .catch(() => setStorageMb(null))
  }, [])

  if (!draft || !saved) return error ? <ErrorText error={error} /> : <p className="muted">Loading…</p>

  const set = <K extends keyof UserSettings>(key: K, value: UserSettings[K]) => {
    // Functional update: one change may set several keys in a row (AI provider + model).
    setDraft((d) => d && { ...d, [key]: value })
    setStatus({})
  }

  const lookupOff = parseDisabled(draft.web_lookup_disabled)
  const toggleSource = (source: LookupSource, on: boolean) => {
    const next = new Set(lookupOff)
    if (on) next.delete(source)
    else next.add(source)
    // Same order the server stores, so an unchanged set doesn't read as an edit.
    set(
      'web_lookup_disabled',
      SOURCES.map((s) => s.value)
        .filter((v) => next.has(v))
        .join(','),
    )
    if (!on && draft.web_lookup_source === source) set('web_lookup_source', 'auto')
  }

  const repoOff = new Set((draft.web_repo_disabled ?? '').split(',').filter(Boolean))
  const toggleRepoSource = (source: RepoSource, on: boolean) => {
    const next = new Set(repoOff)
    if (on) next.delete(source)
    else next.add(source)
    set('web_repo_disabled', REPO_SOURCES.filter((v) => next.has(v)).join(','))
  }

  const changed = (id: SectionId) => SECTIONS[id].filter((k) => draft[k] !== saved[k])
  const pick = (from: UserSettings, id: SectionId) => Object.fromEntries(SECTIONS[id].map((k) => [k, from[k]]))

  const apply = (id: SectionId, r: SettingsResponse) => {
    setSaved(r.settings)
    // Keep unsaved edits in the other cards.
    setDraft((d) => d && ({ ...d, ...pick(r.settings, id) } as UserSettings))
    setEnvOverrides(r.env_overrides)
    setNcbi(r.ncbi_api_key)
    setAiKeys(r.ai_keys)
    setGithubToken(r.github_token ?? null)
    setAiEnabled(r.settings.ai_enabled)
    setStarsEnabled(r.settings.web_repos_enabled === true)
    setTexEnabled(r.settings.tex_rendering_enabled)
    setLookupPrefs(r.settings.web_lookup_source, r.settings.web_lookup_disabled)
  }

  // A settings file was imported: every card shows the stored values again.
  const imported = (r: SettingsResponse) => {
    setSaved(r.settings)
    setDraft(r.settings)
    setEnvOverrides(r.env_overrides)
    setNcbi(r.ncbi_api_key)
    setAiKeys(r.ai_keys)
    setGithubToken(r.github_token ?? null)
    setAiEnabled(r.settings.ai_enabled)
    setStarsEnabled(r.settings.web_repos_enabled === true)
    setTexEnabled(r.settings.tex_rendering_enabled)
    setLookupPrefs(r.settings.web_lookup_source, r.settings.web_lookup_disabled)
    setStatus({})
  }

  const run = async (id: SectionId, fn: () => Promise<SettingsResponse>, done: string) => {
    setBusy(id)
    setErrors((e) => ({ ...e, [id]: '' }))
    setStatus({})
    try {
      apply(id, await fn())
      setStatus({ [id]: done })
    } catch (err) {
      setErrors((e) => ({ ...e, [id]: (err as Error).message }))
    } finally {
      setBusy(null)
    }
  }

  const save = (id: SectionId) => (e: FormEvent) => {
    e.preventDefault()
    const keys = changed(id)
    if (!keys.length) return
    void run(id, () => api.updateSettings(Object.fromEntries(keys.map((k) => [k, draft[k]]))), 'Saved.')
  }

  const saveBar = (id: SectionId): ReactNode => {
    const dirty = changed(id).length > 0
    return (
      <>
        <div className="actions">
          <button disabled={busy !== null || !dirty}>{busy === id ? 'Saving…' : 'Save'}</button>
          {dirty && (
            <button
              type="button"
              className="link"
              onClick={() => setDraft((d) => d && ({ ...d, ...pick(saved, id) } as UserSettings))}
            >
              Discard changes
            </button>
          )}
          {status[id] && <span className="muted small">{status[id]}</span>}
        </div>
        <ErrorText error={errors[id]} />
      </>
    )
  }

  const panels: Record<GroupId, ReactNode> = {
    appearance: (
      <>
        <div className="card settings-section">
          <h3>Appearance</h3>
          <p className="muted small">Theme, mode, zoom and density are stored in this browser.</p>
          <div className="settings-theme">
            <ThemePicker />
          </div>
          <DisplayControls />
        </div>

        <div className="card settings-section">
          <h3>Accessibility</h3>
          <p className="muted small">Extra aids, off by default. Stored in this browser.</p>
          <label className="check">
            <input
              type="checkbox"
              checked={a11y.skipLink}
              onChange={(e) => saveA11y({ ...a11y, skipLink: e.target.checked })}
            />
            Show a "Skip to content" link on the first Tab press
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={a11y.focusRing}
              onChange={(e) => saveA11y({ ...a11y, focusRing: e.target.checked })}
            />
            Stronger focus indicators
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={a11y.contrast}
              onChange={(e) => saveA11y({ ...a11y, contrast: e.target.checked })}
            />
            Higher contrast text
          </label>
        </div>

        <form onSubmit={save('display')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Display</h3>
            <label className="check">
              <input
                type="checkbox"
                checked={draft.tex_rendering_enabled}
                onChange={(e) => set('tex_rendering_enabled', e.target.checked)}
              />
              Render TeX ($…$) in titles and abstracts
            </label>
            {saveBar('display')}
          </div>
        </form>

        <div className="card settings-section">
          <h3>Sidebar</h3>
          <p className="muted small">
            Choose which pages appear in the sidebar. Home, Library, Projects, Authors and Settings always do. Stored in
            this browser.
          </p>
          <div className="sidebar-toggles">
            {PAGE_OPTIONS.map((o) => (
              <label key={o.key} className="check">
                <input
                  type="checkbox"
                  checked={pages[o.key]}
                  onChange={(e) => setSidebarPage(o.key, e.target.checked)}
                />
                <span>
                  {o.label} <span className="muted small">· {o.description}</span>
                </span>
              </label>
            ))}
          </div>
        </div>

        <PaperTableSettings />
      </>
    ),
    library: (
      <>
        <form onSubmit={save('feed')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Home feed</h3>
            <FeedList
              // Remount on save/revert so the rows match what is stored.
              key={`${saved.web_feeds}|${saved.home_feed_url}`}
              stored={saved?.web_feeds ?? ''}
              legacy={saved?.home_feed_url ?? ''}
              onChange={(next) => {
                // The list supersedes the single legacy URL once it is saved.
                set('web_feeds', serializeFeeds(next))
                set('home_feed_url', '')
              }}
            />
            <label className="field">
              <span>Cache retention (days)</span>
              <input
                type="number"
                min={1}
                max={3650}
                step={1}
                required
                value={draft.rss_cache_retention_days}
                onChange={(e) => set('rss_cache_retention_days', Math.trunc(Number(e.target.value)))}
              />
              <span className="muted small">
                Days of feed entries kept locally before pruning; permanently dismissed papers are always kept.
              </span>
            </label>
            {saveBar('feed')}
          </div>
        </form>

        <FeedRules />
        <form onSubmit={save('search')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Search</h3>
            <label className="check">
              <input
                type="checkbox"
                checked={draft.search_history_enabled}
                onChange={(e) => set('search_history_enabled', e.target.checked)}
              />
              Save search terms for autocomplete suggestions
            </label>
            <label className="field">
              <span>Max history entries</span>
              <input
                type="number"
                min={1}
                max={10000}
                step={1}
                required
                disabled={!draft.search_history_enabled}
                value={draft.search_history_max}
                onChange={(e) => set('search_history_max', Math.trunc(Number(e.target.value)))}
              />
              <span className="muted small">
                Oldest terms are pruned when the limit is reached. Terms are kept in this browser ({historyCount}{' '}
                saved).
              </span>
            </label>
            <div className="actions">
              <button
                type="button"
                className="link"
                disabled={historyCount === 0}
                onClick={() => {
                  clearHistory()
                  setHistoryCount(0)
                }}
              >
                Clear search history
              </button>
            </div>
            {saveBar('search')}
          </div>
        </form>
        <form onSubmit={save('lookup')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Metadata lookup</h3>
            <div className="field">
              <span>Sources</span>
              {SOURCES.filter((o) => o.value !== 'ai' || draft.ai_enabled || lookupOff.has('ai')).map((o) => {
                const on = !lookupOff.has(o.value)
                // The last non-AI source can't be switched off.
                const lastOn =
                  on &&
                  o.value !== 'ai' &&
                  SOURCES.every((s) => s.value === 'ai' || s.value === o.value || lookupOff.has(s.value))
                return (
                  <label key={o.value} className="check" title={lastOn ? 'At least one source stays on' : undefined}>
                    <input
                      type="checkbox"
                      checked={on}
                      disabled={lastOn}
                      onChange={(e) => toggleSource(o.value, e.target.checked)}
                    />
                    {o.label}
                  </label>
                )
              })}
              <span className="muted small">
                Switched-off sources are hidden in Retrieve metadata (paper page and Library batch edit).
              </span>
            </div>
            <label className="field">
              <span>Default source</span>
              <select
                value={draft.web_lookup_source}
                onChange={(e) => set('web_lookup_source', e.target.value as DefaultLookupSource)}
              >
                <option value="auto">Auto (arXiv papers → arXiv, bioRxiv/medRxiv DOIs → bioRxiv, else Crossref)</option>
                {SOURCES.filter((o) => o.value !== 'ai' && !lookupOff.has(o.value)).map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
              <span className="muted small">
                Preselected and listed first in Retrieve metadata. Auto uses the first source still on when its pick
                is switched off.
              </span>
            </label>
            {saveBar('lookup')}
          </div>
        </form>
        <form onSubmit={save('repos')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Repository links</h3>
            <p className="muted small">
              Where "Find repositories" looks for a paper's code and data (paper page, Library selection, maintenance).
              Every link it finds waits for Confirm or Reject.
            </p>
            <div className="field">
              <span>Sources</span>
              {REPO_SOURCES.map((s) => (
                <label key={s} className="check">
                  <input
                    type="checkbox"
                    checked={!repoOff.has(s)}
                    onChange={(e) => toggleRepoSource(s, e.target.checked)}
                  />
                  {REPO_SOURCE_LABELS[s].label} <span className="muted small">({REPO_SOURCE_LABELS[s].hint})</span>
                </label>
              ))}
            </div>
            {admin && (
              <label className="field">
                <span>GitHub token (server-wide)</span>
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={draft.GITHUB_TOKEN ?? ''}
                  placeholder={githubToken?.set ? 'Enter a new token to replace it' : 'Paste a GitHub token'}
                  onChange={(e) => set('GITHUB_TOKEN', e.target.value.trim())}
                />
                <span className="muted small">
                  {githubToken?.source === 'env'
                    ? `Set by the server environment (…${githubToken.last4}); it takes precedence.`
                    : githubToken?.set
                      ? `Token saved (…${githubToken.last4}).`
                      : 'Not set: GitHub search runs fewer, slower queries.'}{' '}
                  A fine-grained token with read-only access to public repositories is enough.
                </span>
              </label>
            )}
            {admin && githubToken?.source === 'settings' && (
              <div className="actions">
                <button
                  type="button"
                  className="link danger-link"
                  disabled={busy !== null}
                  onClick={() => run('repos', () => api.updateSettings({ GITHUB_TOKEN: '' }), 'GitHub token removed.')}
                >
                  Remove GitHub token
                </button>
              </div>
            )}
            <RejectedReset />
            {saveBar('repos')}
          </div>
        </form>
        <form onSubmit={save('contacts')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Contacts &amp; API keys</h3>
            <p className="muted small">Email addresses linXiv sends to metadata services. Leave empty to send none.</p>
            {CONTACTS.map((c) => (
              <label key={c.key} className="field">
                <span>{c.label}</span>
                <input
                  type="email"
                  value={draft[c.key]}
                  placeholder="you@example.org"
                  onChange={(e) => set(c.key, e.target.value.trim())}
                />
                <span className="muted small">
                  {c.hint}
                  {envOverrides.includes(c.key) && (
                    <strong> The server sets {c.key} in its environment, which takes precedence.</strong>
                  )}
                </span>
              </label>
            ))}
            <label className="field">
              <span>NCBI API key (PubMed)</span>
              <input
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={draft.NCBI_API_KEY}
                placeholder={ncbi?.set ? 'Enter a new key to replace it' : 'Paste your NCBI API key'}
                onChange={(e) => set('NCBI_API_KEY', e.target.value.trim())}
              />
              <span className="muted small">
                {ncbi?.source === 'env'
                  ? `Set by the server environment (…${ncbi.last4}); it takes precedence.`
                  : ncbi?.set
                    ? `Key saved (…${ncbi.last4}).`
                    : 'Not set.'}{' '}
                Raises PubMed lookups from 3 to 10 per second.{' '}
                <a href="https://support.nlm.nih.gov/kbArticle/?pn=KA-05317" target="_blank" rel="noreferrer">
                  How to get one
                </a>
              </span>
            </label>
            {ncbi?.source === 'settings' && (
              <div className="actions">
                <button
                  type="button"
                  className="link danger-link"
                  disabled={busy !== null}
                  onClick={() =>
                    run('contacts', () => api.updateSettings({ NCBI_API_KEY: '' }), 'NCBI API key removed.')
                  }
                >
                  Remove NCBI API key
                </button>
              </div>
            )}
            {saveBar('contacts')}
          </div>
        </form>
        <FullTextIndex />
        <PdfTextIndex />
        <VersionMonitor />
        <PdfLayout />
      </>
    ),
    server: (
      <>
        <form onSubmit={save('storage')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>Storage</h3>
            <label className="field">
              <span>Total PDF storage limit (MB)</span>
              <input
                type="number"
                min={1}
                step={1}
                required
                value={draft.pdf_save_limit_mb}
                onChange={(e) => set('pdf_save_limit_mb', Math.trunc(Number(e.target.value)))}
              />
              <span className="muted small">
                Downloads and imports stop once saved PDFs reach this total.
                {storageMb !== null && ` Currently using ${storageMb.toFixed(1)} MB.`}
              </span>
            </label>
            {saveBar('storage')}
          </div>
        </form>

        <LoginSettings />
        <Backup onSettingsImported={imported} />
        {admin && (
          <>
            <form onSubmit={save('logs')} onKeyDown={formSubmitOnCtrlEnter}>
              <AppLogs level={draft.web_log_level} onLevel={(v) => set('web_log_level', v)} footer={saveBar('logs')} />
            </form>
            <ActivityLog />
          </>
        )}
      </>
    ),
    ai: (
      <>
        <form onSubmit={save('ai')} onKeyDown={formSubmitOnCtrlEnter}>
          <AiSettings
            draft={draft}
            saved={saved}
            keys={aiKeys}
            envOverrides={envOverrides}
            set={set}
            onKeys={setAiKeys}
            footer={saveBar('ai')}
          />
        </form>

        <OrcidBackfill />
      </>
    ),
    tags: (
      <>
        <form onSubmit={save('tags')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>AI tag suggestions</h3>
            <p className="muted small">
              The model first suggests tags without seeing your library's tags. Each suggestion is then matched to the
              vocabulary (your library's tags and the CSV below): spelling variants and aliases always merge, close
              tags merge by similarity, and unclear ones go to a second, short request. The paper page and the Library
              batch panel can pick another mode for one run.
            </p>
            <label className="field">
              <span>Mode</span>
              <select value={draft.web_tag_mode} onChange={(e) => set('web_tag_mode', e.target.value as TagMode)}>
                {TAG_MODES.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}: {m.hint}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>New tags per paper</span>
              <input
                type="number"
                min={-1}
                max={6}
                step={1}
                required
                value={draft.web_tag_max_new}
                onChange={(e) => set('web_tag_max_new', Math.trunc(Number(e.target.value)))}
              />
              <span className="muted small">-1 uses the mode's own limit. Hard mode never adds new tags.</span>
            </label>
            <label className="field">
              <span>Preference for frequent tags</span>
              <input
                type="number"
                min={0}
                max={30}
                step={1}
                required
                value={draft.web_tag_freq_weight}
                onChange={(e) => set('web_tag_freq_weight', Math.trunc(Number(e.target.value)))}
              />
              <span className="muted small">
                Similarity points (0 to 30) added for the tag on the most papers, less for rarer tags. Breaks ties
                toward tags you use often. 0 turns it off.
              </span>
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={draft.web_tag_use_pdf}
                onChange={(e) => set('web_tag_use_pdf', e.target.checked)}
              />
              Read the saved PDF's text too (first 5 pages); papers without a PDF use the abstract
            </label>
            {saveBar('tags')}
          </div>
        </form>
        <TagVocabSettings />
      </>
    ),
    integrations: (
      <>
        {admin && (
          <form onSubmit={save('mcp')} onKeyDown={formSubmitOnCtrlEnter}>
            <McpSettings draft={draft} saved={saved} set={set} footer={saveBar('mcp')} />
          </form>
        )}
        <ClipTokenSettings />
        <form onSubmit={save('stars')} onKeyDown={formSubmitOnCtrlEnter}>
          <div className="card settings-section">
            <h3>GitHub stars</h3>
            <p className="muted small">
              Import your starred GitHub repositories and star lists into this library. Each README is saved as a PDF
              and its text is searchable on the GitHub stars page. Off until you switch it on.
            </p>
            <label className="check">
              <input
                type="checkbox"
                checked={draft.web_repos_enabled}
                onChange={(e) => set('web_repos_enabled', e.target.checked)}
              />
              Show the GitHub stars page
            </label>
            {saveBar('stars')}
            {saved.web_repos_enabled && (
              <>
                <GithubConnect />
                <details className="github-public">
                  <summary className="small">Without linking: public stars of a GitHub user</summary>
                  <label className="field">
                    <span>GitHub user name</span>
                    <input
                      type="text"
                      value={draft.web_github_username}
                      maxLength={39}
                      onChange={(e) => set('web_github_username', e.target.value.trim())}
                    />
                    <span className="muted small">
                      Used only while no GitHub account is linked: that user's public stars, no star lists.
                    </span>
                  </label>
                  {saveBar('stars')}
                </details>
              </>
            )}
          </div>
        </form>
      </>
    ),
    admin: (
      <>
        <MultiUserSettings />
        <MaintenanceSettings />
      </>
    ),
    shortcuts: (
      <>
        <div className="card settings-section">
          <h3>Keyboard shortcuts</h3>
          <table className="shortcut-table">
            <tbody>
              {SHORTCUTS.map((s) => (
                <tr key={s.id}>
                  <td className="nowrap">
                    {s.keys.map((k) => (
                      <kbd key={k}>{k}</kbd>
                    ))}
                  </td>
                  <td>{s.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </>
    ),
    about: admin ? (
      <form onSubmit={save('update')} onKeyDown={formSubmitOnCtrlEnter}>
        <AboutSettings
          draft={draft}
          set={set}
          footer={saveBar('update')}
        />
      </form>
    ) : (
      <AboutBasic />
    ),
  }

  // Picking a group by hand takes over the URL so a reload doesn't jump back to a stale hash.
  const select = (id: GroupId) => {
    setActive(id)
    if (hash !== '') void navigate({ pathname, search }, { replace: true })
  }

  return (
    <section className="settings">
      <div className="settings-head">
        <h2>Settings</h2>
      </div>
      <div className="settings-grid">
        {/* Plain nav, not a tablist: each group's section links sit between the
            buttons, which a tablist may not contain. Tab moves through all of them. */}
        <nav className="settings-nav" aria-label="Settings groups">
          {groups.map((g) => [
            <button
              key={g.id}
              type="button"
              id={`settings-tab-${g.id}`}
              aria-controls="settings-panel"
              aria-current={shown === g.id ? 'true' : undefined}
              className={shown === g.id ? 'active' : ''}
              onClick={() => select(g.id)}
            >
              <span aria-hidden="true" className="settings-nav-icon">
                {g.icon}
              </span>
              {g.label}
            </button>,
            shown === g.id && (
              <SettingsSubnav key={`${g.id}-sections`} group={g.id} panel={panelRef} section={hashSection} />
            ),
          ])}
        </nav>
        <div
          key={shown}
          ref={panelRef}
          id="settings-panel"
          role="region"
          aria-labelledby={`settings-tab-${shown}`}
          className="settings-panel"
        >
          {panels[shown]}
        </div>
      </div>
    </section>
  )
}
