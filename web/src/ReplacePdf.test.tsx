import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import ReplacePdf from './ReplacePdf'
import type { Paper } from './types'

const paper = (over: Partial<Paper> = {}) =>
  ({ source_id: 'doi:10.1000/a', has_pdf: true, pdf_file: '2020/old.pdf', downloaded_source: false, ...over }) as Paper

const view = (over: Partial<Paper> = {}, highlights = 0) => {
  const onReplaced = vi.fn()
  render(<ReplacePdf paper={paper(over)} highlights={highlights} disabled={false} onReplaced={onReplaced} />)
  return onReplaced
}
const pick = () =>
  fireEvent.change(screen.getByLabelText('New PDF file'), {
    target: { files: [new File(['x'.repeat(2048)], 'new.pdf', { type: 'application/pdf' })] },
  })
const confirm = () => fireEvent.click(screen.getByRole('button', { name: 'Replace PDF' }))

describe('ReplacePdf', () => {
  afterEach(() => vi.restoreAllMocks())

  it('names both files and uploads only after confirming', async () => {
    const put = vi.spyOn(api, 'replacePdf').mockResolvedValue({ source_id: 'doi:10.1000/a', size_bytes: 2048 })
    const index = vi.spyOn(api, 'indexPdfText')
    const onReplaced = view()
    pick()
    const text = screen.getByRole('dialog').textContent
    expect(text).toContain('2020/old.pdf will be permanently replaced by new.pdf (2.0 KB)')
    expect(text).toContain('The old PDF is not kept')
    expect(text).not.toContain('highlight')
    expect(put).not.toHaveBeenCalled()
    confirm()
    await waitFor(() => expect(onReplaced).toHaveBeenCalledTimes(1))
    expect(put.mock.calls[0][1].name).toBe('new.pdf')
    expect(index).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('uploads nothing on Cancel', () => {
    const put = vi.spyOn(api, 'replacePdf')
    view()
    pick()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(put).not.toHaveBeenCalled()
  })

  it('warns about highlights', () => {
    view({}, 5)
    pick()
    expect(screen.getByRole('dialog').textContent).toContain('This paper has 5 highlights. They stay, but may not line up')
  })

  it('shows the error and does not report a replacement', async () => {
    vi.spyOn(api, 'replacePdf').mockRejectedValue(new Error('not a PDF file'))
    const onReplaced = view()
    pick()
    confirm()
    await waitFor(() => expect(screen.getByText('not a PDF file')).toBeTruthy())
    expect(onReplaced).not.toHaveBeenCalled()
  })

  it('indexes the new text of an indexed paper, and says when that fails', async () => {
    vi.spyOn(api, 'replacePdf').mockResolvedValue({ source_id: 'doi:10.1000/a', size_bytes: 1 })
    const index = vi.spyOn(api, 'indexPdfText').mockRejectedValue(new Error('no text layer'))
    const onReplaced = view({ downloaded_source: true })
    pick()
    confirm()
    await waitFor(() => expect(onReplaced).toHaveBeenCalledTimes(1))
    expect(index).toHaveBeenCalledWith('doi:10.1000/a')
    expect(screen.getByText(/still uses the old PDF’s text: no text layer/)).toBeTruthy()
  })

  it('leaves the index of an arXiv paper alone', async () => {
    vi.spyOn(api, 'replacePdf').mockResolvedValue({ source_id: 'arxiv:1', size_bytes: 1 })
    const index = vi.spyOn(api, 'indexPdfText')
    const onReplaced = view({ source_id: 'arxiv:1', downloaded_source: true })
    pick()
    confirm()
    await waitFor(() => expect(onReplaced).toHaveBeenCalled())
    expect(index).not.toHaveBeenCalled()
  })
})
