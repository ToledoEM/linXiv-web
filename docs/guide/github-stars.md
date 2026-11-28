# GitHub stars

The GitHub stars page keeps your starred GitHub repositories in the library, next to the papers. Each repository's README is saved as a PDF, and its text is searchable along with the name, description and topics. Your GitHub star lists become filters.

The page is off until you switch it on in **Settings → Integrations → GitHub stars**. Each library has its own stars.

## Link your GitHub account

Stars of public repositories can be read by anyone, but your own stars and your star lists come only when you give linXiv-web access. Click **Link GitHub account** in the GitHub stars card:

1. GitHub opens in a new tab and asks for a short code. linXiv-web shows the code and has already copied it: paste it and click **Continue**.
2. GitHub shows what the linXiv-web app may do (read your stars) and asks you to **Authorize** it.
3. Back in linXiv-web, the card turns "Linked to" your GitHub login by itself.

The token stays on the server, encrypted, and the browser never receives it. GitHub's tokens expire after 8 hours, and linXiv-web renews them. **Unlink** forgets the token on the server; to end the access at GitHub as well, revoke linXiv-web at github.com/settings/applications.

Without linking, the public stars of a GitHub user name can be imported under "Without linking", without star lists.

With a linked GitHub account, repository search on papers ([Find repositories](papers.md#repositories)) uses its token too.

## Import

Once your account is linked, **Import stars and lists** in the same Settings card starts the import. It runs in the background on the server, so you can leave the page; the card shows its progress, and it can be run again at any time:

- every starred repository: name, link, description, language, topics, stars, license, homepage and the date you starred it;
- your star lists and which repositories are in each;
- each README, as GitHub renders it, printed to a PDF with its images: one page at GitHub's width, as tall as the README. A very long README is split into a few pages of the largest size a PDF allows. A README that has not changed since the last import is not printed again.

A repository you no longer star is marked **unstarred** and hidden from the list, but kept; **Include unstarred** shows it. If GitHub's rate limit runs out during an import, the import stops with a note and the next one carries on.

README images come from the internet. linXiv-web fetches only http(s) links to public addresses, caps the size of each file and of the whole README, and sends your GitHub token only to GitHub's own hosts. An image that can't be fetched leaves an empty box in the PDF.

**Add repository** on the GitHub stars page adds one repository by its GitHub link or `owner/name`, with its README PDF, without importing every star. A private one needs a linked account that can read it. Imports never mark a repository added this way as unstarred.

## The list

The GitHub stars page is a table like the Library: name, description, language, star lists, stars, the date you starred it, last update and whether the README PDF is there. Search covers name, description, topics and README text. Filter by star list and language. Click any column header to sort by it and click again to reverse: text columns start A to Z, stars and dates highest first, and empty values always come last. Filters, sort and page are kept in the address bar. **Export CSV** downloads the repositories the filters show.

## The repository page

Click a repository's name to open its page, laid out like a paper: the README PDF in the reader on the left, the details on the right, with the same draggable bar between them. The reader has page navigation, zoom and find; README PDFs have no highlights.

The details side lists description, topics, language, stars, license, homepage, star lists, the dates, and the papers linked to the repository. **Link to a paper** finds a paper by title, DOI or arXiv id and adds the repository to that paper's code links. **Fetch README again** prints the README anew. **Remove here** deletes the repository and its README PDF from the library; a starred one stays starred on GitHub, so the next import brings it back.

## GitHub sign-in on a server (admins)

Nothing to set up: linXiv-web links accounts through its own GitHub App (read-only Starring access, device flow). To use an app of your own instead, give the server `GITHUB_OAUTH_CLIENT_ID`; with `GITHUB_OAUTH_CLIENT_SECRET` too, linking goes through GitHub's Authorize page and back (set `LINXIV_WEB_PUBLIC_URL` behind a reverse proxy). See [Admin Server Configuration](../reference/configuration.md).
