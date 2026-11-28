import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import MetadataEditor from './MetadataEditor'
import type { Paper } from './types'

const paper = {
  source_id: 'doi:10.1/x',
  title: 'A paper',
  authors: ['A. Author'],
  published: '2020-01-01',
  summary: '',
  tags: [],
  has_pdf: false,
  repos: [
    { id: 1, url: 'https://github.com/lab/tool', kind: 'code', host: 'github', origin: 'manual', status: 'confirmed', evidence: null, added_at: '' },
    { id: 2, url: 'https://zenodo.org/records/7', kind: 'data', host: 'zenodo', origin: 'pdf', status: 'confirmed', evidence: null, added_at: '' },
  ],
} as unknown as Paper

describe('MetadataEditor repository fields', () => {
  afterEach(() => vi.restoreAllMocks())

  it('prefills confirmed links and saves the edited lists', async () => {
    vi.spyOn(api, 'settings').mockRejectedValue(new Error('offline'))
    const save = vi.spyOn(api, 'saveMetadata').mockResolvedValue(paper)
    const saved = vi.fn(() => Promise.resolve())
    render(<MetadataEditor paper={paper} onSaved={saved} onCancel={() => undefined} />)
    const code = screen.getByLabelText('Code repositories (one per line)') as HTMLTextAreaElement
    const data = screen.getByLabelText('Data repositories (one per line)') as HTMLTextAreaElement
    expect(code.value).toBe('https://github.com/lab/tool')
    expect(data.value).toBe('https://zenodo.org/records/7')
    fireEvent.change(code, { target: { value: 'https://github.com/lab/tool\n\n  github.com/lab/second  ' } })
    fireEvent.change(data, { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][1].repos).toEqual({
      code: ['https://github.com/lab/tool', 'github.com/lab/second'],
      data: [],
    })
    await waitFor(() => expect(saved).toHaveBeenCalled())
  })
})
