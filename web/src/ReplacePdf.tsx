import { useRef, useState } from 'react'
import { api } from './api'
import { ErrorText } from './components'
import ConfirmDialog from './ConfirmDialog'
import { formatBytes } from './format'
import type { Paper } from './types'

/** Paper page: pick a PDF, confirm, and it overwrites the saved one. Nothing is
 *  uploaded before the confirmation. */
export default function ReplacePdf({
  paper,
  highlights,
  disabled,
  onReplaced,
}: {
  paper: Paper
  /** How many highlights the paper has: they are placed by page position. */
  highlights: number
  disabled: boolean
  onReplaced: () => Promise<unknown> | void
}) {
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const sid = paper.source_id

  const replace = async () => {
    if (!file) return
    setBusy(true)
    try {
      await api.replacePdf(sid, file)
      // Search would keep finding the old file's words. arXiv text comes from the TeX source.
      if (paper.downloaded_source && !sid.startsWith('arxiv:')) {
        await api.indexPdfText(sid).catch((err: Error) => {
          setNote(`PDF replaced, but full text search still uses the old PDF’s text: ${err.message}`)
        })
      }
      await onReplaced()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
      setFile(null)
    }
  }

  return (
    <>
      <button type="button" disabled={disabled || busy} onClick={() => input.current?.click()}>
        Replace PDF…
      </button>
      <input
        ref={input}
        type="file"
        hidden
        accept="application/pdf,.pdf"
        aria-label="New PDF file"
        onChange={(e) => {
          setFile(e.target.files?.[0] ?? null)
          setError('')
          setNote('')
          e.target.value = '' // the same file can be picked again after Cancel
        }}
      />
      <ErrorText error={error} />
      {note && <p className="small">{note}</p>}
      <ConfirmDialog
        open={!!file}
        title="Replace this PDF?"
        confirmLabel="Replace PDF"
        busy={busy}
        onConfirm={() => void replace()}
        onCancel={() => setFile(null)}
      >
        {file && (
          <p>
            <span className="mono">{paper.pdf_file ?? 'The saved PDF'}</span> will be permanently replaced by{' '}
            <span className="mono">{file.name}</span> ({formatBytes(file.size)}). The old PDF is not kept and this cannot
            be undone.
          </p>
        )}
        <p className="muted small">Metadata, tags and notes stay as they are.</p>
        {highlights > 0 && (
          <p className="small">
            This paper has {highlights} highlight{highlights === 1 ? '' : 's'}. {highlights === 1 ? 'It stays' : 'They stay'}
            , but may not line up with the new PDF.
          </p>
        )}
      </ConfirmDialog>
    </>
  )
}
