import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import RepoLinks, { RejectedReset } from './RepoLinks'
import type { RepoLink, RepoStatus } from './types'

const link = (id: number, url: string, status: RepoStatus, over: Partial<RepoLink> = {}): RepoLink => ({
  id,
  url,
  kind: 'code',
  host: 'github',
  origin: 'pdf',
  status,
  evidence: '[Code availability] …github.com/lab/tool…',
  added_at: '2026-11-28T10:00:00+00:00',
  ...over,
})

const SID = 'doi:10.1/x'

describe('RepoLinks (review under the metadata)', () => {
  afterEach(() => vi.restoreAllMocks())

  it('lists candidates with evidence, not confirmed links', async () => {
    vi.spyOn(api, 'repoLinks').mockResolvedValue({
      source_id: SID,
      links: [link(1, 'https://github.com/lab/tool', 'confirmed'), link(3, 'https://github.com/lab/other', 'candidate')],
    })
    render(<RepoLinks sourceId={SID} onChanged={() => undefined} />)
    expect(await screen.findByText('Links to review')).toBeTruthy()
    expect(screen.getByText('github.com/lab/other')).toBeTruthy()
    expect(screen.queryByText('github.com/lab/tool')).toBeNull()
    expect(screen.getByText(/PDF text: \[Code availability\]/)).toBeTruthy()
  })

  it('confirm tells the page, reject shows Undo in place, restore works', async () => {
    let links = [link(3, 'https://github.com/lab/other', 'candidate'), link(4, 'https://github.com/old/no', 'rejected')]
    vi.spyOn(api, 'repoLinks').mockResolvedValue({ source_id: SID, links })
    const update = vi.spyOn(api, 'updateRepoLink').mockImplementation((_id, repoId, change) => {
      links = links.map((l) => (l.id === repoId ? { ...l, ...change } : l))
      return Promise.resolve({ source_id: SID, links })
    })
    const changed = vi.fn()
    render(<RepoLinks sourceId={SID} onChanged={changed} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 3, { status: 'rejected' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 3, { status: 'candidate' }))
    expect(changed).not.toHaveBeenCalled()
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(changed).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 4, { status: 'candidate' }))
  })

  it('runs a search', async () => {
    vi.spyOn(api, 'repoLinks').mockResolvedValue({ source_id: SID, links: [] })
    const find = vi.spyOn(api, 'findRepoLinks').mockResolvedValue({
      source_id: SID,
      links: [link(10, 'https://github.com/x/y', 'candidate')],
      new: 1,
    })
    render(<RepoLinks sourceId={SID} onChanged={() => undefined} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Find repositories' }))
    await waitFor(() => expect(find).toHaveBeenCalledWith(SID))
    expect(await screen.findByText('1 new link to review.')).toBeTruthy()
  })
})

describe('RejectedReset', () => {
  afterEach(() => vi.restoreAllMocks())

  it('asks once, then resets', async () => {
    vi.spyOn(api, 'rejectedRepoLinks').mockResolvedValue({ count: 3 })
    const reset = vi.spyOn(api, 'resetRejectedRepoLinks').mockResolvedValue({ reset: 3 })
    render(<RejectedReset />)
    expect(await screen.findByText(/3 rejected links hidden/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reset rejected links' }))
    expect(reset).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Reset rejected links' }))
    await waitFor(() => expect(reset).toHaveBeenCalled())
    expect(await screen.findByText('3 rejected links reset.')).toBeTruthy()
  })
})
