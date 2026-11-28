import type { RepoOrigin, RepoSource } from './types'

const HOSTS: Record<string, string> = {
  github: 'GitHub',
  gitlab: 'GitLab',
  bitbucket: 'Bitbucket',
  codeberg: 'Codeberg',
  sourceforge: 'SourceForge',
  zenodo: 'Zenodo',
  figshare: 'figshare',
  dryad: 'Dryad',
  osf: 'OSF',
  dataverse: 'Dataverse',
  huggingface: 'Hugging Face',
  other: 'Link',
}

export const ORIGINS: Record<RepoOrigin, string> = {
  manual: 'added by hand',
  pdf: 'PDF text',
  huggingface: 'Hugging Face Papers',
  crossref: 'Crossref',
  datacite: 'DataCite',
  zenodo: 'Zenodo',
  github: 'GitHub search',
  citation_cff: 'CITATION.cff',
}

export const hostLabel = (host: string) => HOSTS[host] ?? host

export const REPO_SOURCE_LABELS: Record<RepoSource, { label: string; hint: string }> = {
  pdf: { label: 'PDF text', hint: 'links and data DOIs in the saved PDF' },
  huggingface: { label: 'Hugging Face Papers', hint: 'arXiv papers only' },
  crossref: {
    label: 'Crossref relations',
    hint: 'supplements the publisher registered',
  },
  datacite: {
    label: 'DataCite relations',
    hint: 'when Crossref has no record of the DOI',
  },
  zenodo: {
    label: 'Zenodo',
    hint: 'records that supplement or cite the paper',
  },
  github: {
    label: 'GitHub search',
    hint: 'kept only when the README names the paper',
  },
}
