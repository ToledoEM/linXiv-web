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

describe('RepoLinks', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows confirmed links by kind and candidates with their evidence', async () => {
    vi.spyOn(api, 'repoLinks').mockResolvedValue({
      source_id: SID,
      links: [
        link(1, 'https://github.com/lab/tool', 'confirmed'),
        link(2, 'https://zenodo.org/records/7', 'confirmed', {
          kind: 'data',
          host: 'zenodo',
        }),
        link(3, 'https://github.com/lab/other', 'candidate'),
      ],
    })
    render(<RepoLinks sourceId={SID} readOnly={false} />)
    expect(await screen.findByText('github.com/lab/tool')).toBeTruthy()
    expect(screen.getByText('Code', { selector: 'dt' })).toBeTruthy()
    expect(screen.getByText('Data', { selector: 'dt' })).toBeTruthy()
    expect(screen.getByText('Links to review')).toBeTruthy()
    expect(screen.getByText(/PDF text: \[Code availability\]/)).toBeTruthy()
  })

  it('confirms, rejects with Undo in place, and restores', async () => {
    let links = [link(3, 'https://github.com/lab/other', 'candidate'), link(4, 'https://github.com/old/no', 'rejected')]
    vi.spyOn(api, 'repoLinks').mockResolvedValue({ source_id: SID, links })
    const update = vi.spyOn(api, 'updateRepoLink').mockImplementation((_id, repoId, change) => {
      links = links.map((l) => (l.id === repoId ? { ...l, ...change } : l))
      return Promise.resolve({ source_id: SID, links })
    })
    render(<RepoLinks sourceId={SID} readOnly={false} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 3, { status: 'rejected' }))
    // still in the review list, now with Undo
    const undo = await screen.findByRole('button', { name: 'Undo' })
    expect(screen.getByText('Rejected.')).toBeTruthy()
    fireEvent.click(undo)
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 3, { status: 'candidate' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 3, { status: 'confirmed' }))
    // older rejected link: restore from the collapsed list
    expect(screen.getByText('Rejected (1)')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(update).toHaveBeenCalledWith(SID, 4, { status: 'candidate' }))
  })

  it('adds a link by hand and runs a search', async () => {
    vi.spyOn(api, 'repoLinks').mockResolvedValue({ source_id: SID, links: [] })
    const add = vi.spyOn(api, 'addRepoLink').mockResolvedValue({
      source_id: SID,
      links: [link(9, 'https://github.com/me/mine', 'confirmed')],
    })
    const find = vi.spyOn(api, 'findRepoLinks').mockResolvedValue({
      source_id: SID,
      links: [link(9, 'https://github.com/me/mine', 'confirmed'), link(10, 'https://github.com/x/y', 'candidate')],
      new: 1,
    })
    render(<RepoLinks sourceId={SID} readOnly={false} />)
    fireEvent.change(await screen.findByLabelText('Add a link'), {
      target: { value: 'github.com/me/mine' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(add).toHaveBeenCalledWith(SID, 'github.com/me/mine', undefined))
    fireEvent.click(screen.getByRole('button', { name: 'Find repositories' }))
    await waitFor(() => expect(find).toHaveBeenCalledWith(SID))
    expect(await screen.findByText('1 new link to review.')).toBeTruthy()
  })

  it('read-only: links only, no actions', async () => {
    vi.spyOn(api, 'repoLinks').mockResolvedValue({
      source_id: SID,
      links: [link(1, 'https://github.com/lab/tool', 'confirmed'), link(3, 'https://github.com/a/b', 'candidate')],
    })
    render(<RepoLinks sourceId={SID} readOnly />)
    expect(await screen.findByText('github.com/lab/tool')).toBeTruthy()
    expect(screen.queryByText('Links to review')).toBeNull()
    expect(screen.queryByRole('button')).toBeNull()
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
    expect(screen.getByText('Rejected links can be suggested again on the next search.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reset rejected links' }))
    await waitFor(() => expect(reset).toHaveBeenCalled())
    expect(await screen.findByText('3 rejected links reset.')).toBeTruthy()
  })

  it('nothing to reset: button off', async () => {
    vi.spyOn(api, 'rejectedRepoLinks').mockResolvedValue({ count: 0 })
    render(<RejectedReset />)
    await screen.findByText(/0 rejected links hidden/)
    expect(
      (
        screen.getByRole('button', {
          name: 'Reset rejected links',
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true)
  })
})
