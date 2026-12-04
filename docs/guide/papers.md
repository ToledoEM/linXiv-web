# Paper page

Each paper has its own page with metadata, abstract, tags, projects, notes, highlights and the PDF.

![Paper page with the PDF on the left and the details on the right](../assets/screenshots/paper.png)

## Metadata

The top of the details pane shows id, title, authors, publication date, categories, version and tags. DOI, journal, comment and link are under the abstract. **Edit metadata** opens an editor that can look the paper up in Crossref, arXiv, OpenAlex, PubMed or bioRxiv/medRxiv and show the result next to the stored values. Pick the fields to take, then save. The default lookup source and which sources are on are set in **Settings → Library → Metadata lookup**.

The diff also lists the BibTeX fields the source holds that linXiv has no column for, marked *(BibTeX)*: entry type, volume, issue, pages, month, publisher, ISSN and so on. Ticked ones are saved with the record, and the BibTeX export of a Library selection writes them. **BibTeX details** under the abstract shows the stored ones and the **Metadata source**: where the record you saved last came from (Crossref, PubMed, bioRxiv, arXiv, OpenAlex, a BibTeX import, the PDF file name or AI cleanup), or "not recorded". Papers saved before this feature, or edited by hand only, show no fields and no source until a looked-up record is saved. The maintenance operation [Refresh metadata](../server-admin/maintenance.md) asks the recorded source again.

A paper can be saved without authors; linXiv then stores the author as `Unknown`.

## Repositories

A paper's code and data repositories are part of its metadata. The metadata block lists them as **Code** and **Data** rows, next to DOI, journal and link. **Edit metadata** has a **Code repositories** and a **Data repositories** field, one repository URL or data DOI per line, such as `https://github.com/owner/repo` or `10.5281/zenodo.123`; they are saved with the rest of the record. linXiv-web stores the canonical form: no `.git`, no `/tree/main`, and a Zenodo DOI saved as its record page. Removing a line removes that link.

**Find repositories**, under the metadata block, searches for links the paper does not have yet:

- the saved PDF's text: links to GitHub, GitLab, Bitbucket, Codeberg, Hugging Face, Zenodo, figshare, Dryad and OSF, and data DOIs. A link found under a "Code availability" or "Data availability" heading says so. When pypdf can't read a PDF, PDFium reads it instead;
- Hugging Face Papers, for arXiv papers: the repository linked to the paper there;
- Crossref relations of the DOI (supplements the publisher registered), or DataCite when Crossref has no record;
- Zenodo: records that name the paper's DOI as what they supplement, document or are cited by. A paper with no DOI is matched by exact title;
- GitHub search by DOI, arXiv id and title, only when no other source found the paper's code. A hit is kept only when the top of its README carries the DOI, the arXiv id or the title. A GitHub repository found by any source is also checked for a Zenodo DOI in its `CITATION.cff`.

A Zenodo link points at the record's latest version; a paper often cites an older version or the id that covers all versions, and the evidence keeps the id it cited.

Nothing found is linked until you choose. Each result is listed under **Links to review** with the source and the text it was found in. **Confirm** links it; **Reject** hides it from later searches, and **Undo** next to it takes the rejection back. Older rejected links sit under **Rejected (N)**, each with **Restore**. **Settings → Library → Repository links** picks the sources and can reset every rejected link at once.

![Links to review after a repository search, each with Confirm and Reject](../assets/screenshots/find-repositories.png)

Library and project selections have the same **Find repositories** action, and the [Find repositories](../server-admin/maintenance.md) maintenance operation searches papers on a schedule.

## PDF reader

**View PDF** opens the PDF to the left of the details. Drag the bar between the two panes to resize them; the width is remembered in your browser. Scrolling inside the PDF stays inside the PDF. On narrow screens the panes stack.

The reader has page navigation and find (<kbd>Ctrl</kbd>/<kbd>Cmd</kbd>+<kbd>F</kbd> or <kbd>/</kbd>). Select text to create a highlight. **Open in new tab** opens the file in the browser's own viewer. **Delete PDF** asks first: it turns into **Undo** and a second **Delete PDF** button, and the file is deleted only when you press that one.

### Replace the PDF

**Replace PDF…** in the PDF section puts a file from your computer in the place of the saved one. Choose the file, check the two file names linXiv-web shows you, then confirm. The old PDF is overwritten and you can't get it back, so download it first if you may need it.

![PDF section with the Replace PDF and Delete PDF buttons](../assets/screenshots/replace-pdf.png)

The paper keeps its metadata, tags and notes, and the new PDF takes over the old file's name on the server. Highlights stay too, but they are tied to positions on the page and may not line up with the new file. If you had indexed the text of a paper that is not from arXiv, linXiv-web indexes the new PDF's text as well.

The button only shows for a paper that already has a PDF.

## Tags, projects and notes

Add tags as a comma-separated list, or use **AI Tags** for suggestions when AI features are on. The Projects section adds the paper to an existing project or reading list, or creates a new one.

Notes are Markdown. **Export .md** saves the paper's notes for Obsidian. **AI summary** writes a summary from the abstract, or from the abstract plus PDF text, and saves it as a note when you ask.

## Full text

For arXiv papers, **Fetch TeX source** downloads the LaTeX source and indexes its text for search. For other papers, **Index PDF text** indexes the PDF's text instead. A background worker can index all pending arXiv papers; see [Settings](settings.md).

## Papers in the shared library

In multi-user mode, a paper opened from the shared library shows its metadata, abstract, tags and PDF, plus a **Copy to my library** button. Accounts that are not admins don't get the editing controls there: edit metadata, tags, projects, AI summary, PDF download, replace or delete, full text and delete. See [Server Admin](../server-admin/index.md#the-shared-library).

## Versions

arXiv version monitoring in **Settings → Library** checks saved arXiv papers for newer versions and lists each one with a link to the paper and a Dismiss button.
