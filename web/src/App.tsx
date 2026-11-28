import { useCallback, useEffect, useRef, useState } from 'react'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useA11y } from './a11y'
import { accountFrom, setAccount, useAccount } from './account'
import { api, setUnauthorizedHandler } from './api'
import { useLibrary } from './library'
import ActivityTray from './ActivityTray'
import Sidebar, { type NavItem } from './Sidebar'
import Login from './pages/Login'
import Setup from './pages/Setup'
import Search from './pages/Search'
import Library from './pages/Library'
import PaperDetail from './pages/PaperDetail'
import Home from './pages/Home'
import Settings from './pages/Settings'
import AddPaper from './pages/AddPaper'
import Trash from './pages/Trash'
import AuthorDetail from './pages/AuthorDetail'
import Authors from './pages/Authors'
import Duplicates from './pages/Duplicates'
import Graph from './pages/Graph'
import Projects from './pages/Projects'
import ProjectDetail from './pages/ProjectDetail'
import ReadingLists from './pages/ReadingLists'
import Tags from './pages/Tags'
import { setTexEnabled } from './texStore'
import { useGlobalShortcuts } from './shortcuts'
import { hiddenPageFor, useSidebarPages } from './sidebarPages'
import StarDetail from './pages/StarDetail'
import Stars from './pages/Stars'
import { useStarsEnabled } from './starsEnabled'

const NAV: NavItem[] = [
  { to: '/', label: 'Home', icon: '⌂', end: true },
  { to: '/library', label: 'Library', icon: '▤' },
  { to: '/projects', label: 'Projects', icon: '◫' },
  { to: '/tags', label: 'Tags', icon: '#', pageKey: 'tags' },
  { to: '/reading', label: 'Reading lists', icon: '☰', pageKey: 'reading' },
  { to: '/graph', label: 'Graph', icon: '⋈', pageKey: 'graph' },
  { to: '/search', label: 'Search', icon: '⌕', pageKey: 'search' },
  { to: '/add', label: 'Add Paper', icon: '＋', pageKey: 'add' },
  { to: '/authors', label: 'Authors', icon: '◎' },
  { to: '/stars', label: 'GitHub stars', icon: '★' },
  { to: '/duplicates', label: 'Duplicates', icon: '⧉', pageKey: 'duplicates' },
  { to: '/trash', label: 'Trash', icon: '⌫', pageKey: 'trash' },
  { to: '/settings', label: 'Settings', icon: '⚙' },
]

type AuthState = { checked: boolean; enabled: boolean; setup: boolean; authenticated: boolean; multiUser: boolean }

export default function App() {
  const [auth, setAuth] = useState<AuthState>({
    checked: false,
    enabled: false,
    setup: false,
    authenticated: false,
    multiUser: false,
  })
  const account = useAccount()
  const library = useLibrary()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const pages = useSidebarPages()
  const starsOn = useStarsEnabled()
  const a11y = useA11y()
  useGlobalShortcuts()

  // A page switched off in Settings → Sidebar is unreachable by URL too (desktop AppShell).
  useEffect(() => {
    if (hiddenPageFor(pathname, pages)) void navigate('/', { replace: true })
  }, [pathname, pages, navigate])

  // After a route change started from the sidebar (or with nothing focused), move focus
  // into <main> so the next Tab continues in the new page. First load keeps the default.
  const mainRef = useRef<HTMLElement>(null)
  const lastPath = useRef(pathname)
  useEffect(() => {
    if (lastPath.current === pathname) return
    lastPath.current = pathname
    const active = document.activeElement
    if (active && active !== document.body && !active.closest('.sidebar')) return
    mainRef.current?.focus({ preventScroll: true })
  }, [pathname])

  // Login state + who is logged in; read again after each login (the role decides
  // which Settings groups show).
  const refreshMe = useCallback(
    () =>
      api
        .me()
        .then((me) => {
          setAccount(accountFrom(me))
          setAuth({
            checked: true,
            enabled: me.auth_enabled,
            setup: me.setup_required,
            authenticated: me.authenticated,
            multiUser: me.multi_user,
          })
        })
        .catch(() => setAuth((a) => ({ ...a, checked: true, enabled: true, setup: false, authenticated: false }))),
    [],
  )

  useEffect(() => {
    setUnauthorizedHandler(() => setAuth((a) => ({ ...a, authenticated: false })))
    void refreshMe()
  }, [refreshMe])

  useEffect(() => {
    if (!auth.authenticated) return
    api
      .settings()
      .then((r) => setTexEnabled(r.settings.tex_rendering_enabled))
      .catch(() => {})
  }, [auth.authenticated])

  if (!auth.checked) return null
  if (auth.setup) {
    return <Setup onDone={() => setAuth((a) => ({ ...a, setup: false, authenticated: true }))} />
  }
  if (!auth.authenticated) {
    return <Login multiUser={auth.multiUser} onLogin={() => void refreshMe()} />
  }

  const logout = async () => {
    await api.logout()
    // Mode may have changed meanwhile (username field on the login page).
    await refreshMe()
    void navigate('/')
  }

  return (
    <div className="layout">
      {/* Opt-in (Settings → Appearance → Accessibility). Focus by script: a real
          #main hash would clobber the Settings section hash. */}
      {a11y.skipLink && (
        <a
          className="skip-link"
          href="#main"
          onClick={(e) => {
            e.preventDefault()
            mainRef.current?.focus()
          }}
        >
          Skip to content
        </a>
      )}
      <Sidebar
        items={NAV.filter((i) => (!i.pageKey || pages[i.pageKey]) && (i.to !== '/stars' || starsOn))}
        onLogout={auth.enabled ? logout : undefined}
        account={account}
      />
      {/* Switching library remounts every page, so each loads from the library in view. */}
      <main id="main" className="content" key={library.view} ref={mainRef} tabIndex={-1}>
        {library.shared && (
          <p className="library-banner" role="status">
            {library.canWrite
              ? 'Shared library: everyone reads it; your changes here are visible to all users.'
              : 'Shared library: read only. Select papers and use Copy to my library to keep them.'}
          </p>
        )}
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/library" element={<Library />} />
          <Route path="/projects" element={<Projects />} />
          <Route path="/projects/:id" element={<ProjectDetail />} />
          <Route path="/reading" element={<ReadingLists />} />
          <Route path="/tags" element={<Tags />} />
          <Route path="/graph" element={<Graph />} />
          <Route path="/search" element={<Search />} />
          <Route path="/paper/*" element={<PaperDetail />} />
          <Route path="/add" element={<AddPaper />} />
          <Route path="/upload" element={<Navigate to="/add" replace />} />
          <Route path="/duplicates" element={<Duplicates />} />
          <Route path="/trash" element={<Trash />} />
          <Route path="/authors" element={<Authors />} />
          <Route path="/authors/:id" element={<AuthorDetail />} />
          <Route path="/stars" element={<Stars />} />
          <Route path="/stars/:id" element={<StarDetail />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/stats" element={<Navigate to="/" replace />} />
          <Route path="*" element={<p className="muted">Page not found.</p>} />
        </Routes>
      </main>
      <ActivityTray />
    </div>
  )
}
