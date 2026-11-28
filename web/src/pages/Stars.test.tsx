import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import GithubConnect from '../GithubConnect'
import { setStarsEnabled } from '../starsEnabled'
import type { GithubStatus, StarRepo, StarsOverview } from '../types'
import StarDetail from './StarDetail'
import Stars from './Stars'

const repo = (id: number, name: string, over: Partial<StarRepo> = {}): StarRepo => ({
  id,
  gh_id: id,
  full_name: name,
  url: `https://github.com/${name}`,
  description: `about ${name}`,
  language: 'Python',
  topics: ['rna'],
  stars: 5,
  private: false,
  starred_at: '2026-05-01T00:00:00Z',
  pushed_at: null,
  license: 'MIT',
  homepage: null,
  default_branch: 'main',
  readme_error: null,
  imported_at: '2026-11-28T10:00:00+00:00',
  removed_upstream: false,
  has_pdf: true,
  lists: [{ id: 1, name: 'Tools', is_private: true }],
  ...over,
})

const overview: StarsOverview = {
  lists: [{ id: 1, name: 'Tools', is_private: true, count: 1 }],
  languages: ['Python'],
  last_import: {
    at: '2026-11-28T10:00:00+00:00',
    signed_in: true,
    username: null,
    starred: 2,
    lists: 1,
    readmes_new: 1,
    readmes_unchanged: 0,
    no_readme: 1,
    removed: 0,
    failed: 0,
    rate_limited: false,
  },
  running: null,
}

const status = (over: Partial<GithubStatus> = {}): GithubStatus => ({
  connected: false,
  login: null,
  scopes: [],
  connected_at: null,
  client_configured: true,
  client_source: 'bundled',
  pending: false,
  method: null,
  flow: 'redirect',
  app: { configured: true, source: 'admin', slug: 'linxiv-web-abc123', url: 'https://github.com/apps/linxiv-web-abc123' },
  ...over,
})

describe('Stars page', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows a table like the Library, filters by list, links to the repository page', async () => {
    setStarsEnabled(true)
    const stars = vi.spyOn(api, 'stars').mockImplementation((_p, onResponse) => {
      onResponse?.(new Response('', { headers: { 'X-Total-Count': '2' } }))
      return Promise.resolve([repo(1, 'lab/tool'), repo(2, 'me/secret', { private: true, lists: [] })])
    })
    vi.spyOn(api, 'starsOverview').mockResolvedValue(overview)
    const start = vi.spyOn(api, 'startStarsImport').mockResolvedValue({} as never)
    render(
      <MemoryRouter initialEntries={['/stars']}>
        <Stars />
      </MemoryRouter>,
    )
    const name = await screen.findByRole('link', { name: 'lab/tool' })
    expect(name.getAttribute('href')).toBe('/stars/1')
    expect(screen.getByRole('columnheader', { name: /Starred/ })).toBeTruthy()
    expect(screen.getByText('private')).toBeTruthy()
    expect(await screen.findByText(/2 repositories · last import 2026-11-28/)).toBeTruthy()
    // every column sorts; second click reverses
    fireEvent.click(screen.getByRole('button', { name: 'Language' }))
    await waitFor(() =>
      expect(stars).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'language', dir: 'asc' }), expect.any(Function)),
    )
    fireEvent.click(screen.getByRole('button', { name: /Language/ }))
    await waitFor(() =>
      expect(stars).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'language', dir: 'desc' }), expect.any(Function)),
    )
    fireEvent.change(screen.getByLabelText('Star list'), { target: { value: '1' } })
    await waitFor(() =>
      expect(stars).toHaveBeenLastCalledWith(expect.objectContaining({ list: 1 }), expect.any(Function)),
    )
    expect(screen.queryByRole('button', { name: 'Import from GitHub' })).toBeNull()
    expect(start).not.toHaveBeenCalled()
  })

  it('adds a repository by URL', async () => {
    setStarsEnabled(true)
    vi.spyOn(api, 'stars').mockResolvedValue([])
    vi.spyOn(api, 'starsOverview').mockResolvedValue({ ...overview, last_import: null })
    const add = vi.spyOn(api, 'addStar').mockResolvedValue(repo(7, 'lab/added'))
    render(
      <MemoryRouter initialEntries={['/stars']}>
        <Stars />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/link your GitHub account and import in Settings/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Add repository'), { target: { value: 'lab/added' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(add).toHaveBeenCalledWith('lab/added'))
  })

  it('section off: points to Settings', async () => {
    setStarsEnabled(false)
    render(
      <MemoryRouter>
        <Stars />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/This section is off/)).toBeTruthy()
  })
})

describe('StarDetail', () => {
  afterEach(() => vi.restoreAllMocks())

  it('repository page: details rail, no PDF empty state with refetch', async () => {
    vi.spyOn(api, 'star').mockResolvedValue(
      repo(1, 'lab/tool', { has_pdf: false, readme_error: 'no README', papers: ['doi:10.1/p'] }),
    )
    const refetch = vi.spyOn(api, 'refetchStarReadme').mockResolvedValue(repo(1, 'lab/tool', { has_pdf: false }))
    render(
      <MemoryRouter initialEntries={['/stars/1']}>
        <Routes>
          <Route path="/stars/:id" element={<StarDetail />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByRole('heading', { name: 'tool' })).toBeTruthy()
    expect(screen.getByText('no README')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'doi:10.1/p' })).toBeTruthy()
    expect(screen.getByRole('separator')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Fetch README again' }))
    await waitFor(() => expect(refetch).toHaveBeenCalledWith(1))
  })
})

describe('GithubConnect', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('Link opens GitHub access page, shows the code, polls until linked', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.spyOn(api, 'githubStatus').mockResolvedValue(status({ flow: 'device' }))
    const tab = { opener: {}, location: { href: '' }, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window)
    vi.spyOn(api, 'githubLink').mockResolvedValue({
      device: { user_code: 'ABCD-1234', verification_uri: 'https://github.com/login/device', expires_in: 900, interval: 1 },
    })
    vi.spyOn(api, 'githubPoll').mockResolvedValueOnce({
      state: 'connected',
      login: 'octo',
      status: status({ connected: true, login: 'octo' }),
    })
    render(<GithubConnect />)
    fireEvent.click(await screen.findByRole('button', { name: 'Link GitHub account' }))
    expect(await screen.findByText('ABCD-1234')).toBeTruthy()
    expect(tab.location.href).toBe('https://github.com/login/device')
    expect(tab.opener).toBeNull()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500)
    })
    expect(await screen.findByText('Linked to octo.')).toBeTruthy()
  })

  it('back from GitHub: linked note, parameter removed', async () => {
    window.history.replaceState(null, '', '/settings?github=linked#integrations')
    vi.spyOn(api, 'githubStatus').mockResolvedValue(status({ connected: true, login: 'octo' }))
    render(<GithubConnect />)
    expect(await screen.findByText('Linked to octo.')).toBeTruthy()
    expect(window.location.search).toBe('')
  })

  it('linked: import runs from Settings in the background, with progress', async () => {
    vi.spyOn(api, 'githubStatus').mockResolvedValue(status({ connected: true, login: 'octo' }))
    const ov = vi
      .spyOn(api, 'starsOverview')
      .mockResolvedValueOnce({ ...overview, running: null })
      .mockResolvedValue({ ...overview, running: { done: 2, total: 10, current: 'lab/tool' } as never })
    const start = vi.spyOn(api, 'startStarsImport').mockResolvedValue({} as never)
    render(<GithubConnect />)
    fireEvent.click(await screen.findByRole('button', { name: 'Import stars and lists' }))
    await waitFor(() => expect(start).toHaveBeenCalled())
    expect(await screen.findByText(/Running in the background: 2\/10 \(lab\/tool\)/)).toBeTruthy()
    expect(ov).toHaveBeenCalled()
  })

  it('not linked: no import button', async () => {
    vi.spyOn(api, 'githubStatus').mockResolvedValue(status())
    render(<GithubConnect />)
    await screen.findByRole('button', { name: 'Link GitHub account' })
    expect(screen.queryByRole('button', { name: 'Import stars and lists' })).toBeNull()
  })

  it('unlink asks once', async () => {
    vi.spyOn(api, 'githubStatus').mockResolvedValue(status({ connected: true, login: 'octo' }))
    const off = vi.spyOn(api, 'githubDisconnect').mockResolvedValue(status())
    render(<GithubConnect />)
    fireEvent.click(await screen.findByRole('button', { name: 'Unlink' }))
    expect(off).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Unlink' }))
    await waitFor(() => expect(off).toHaveBeenCalled())
  })
})
