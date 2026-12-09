<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo.svg" alt="linXiv-web" width="120">
  </picture>
</p>

# linXiv-web

[![CI](https://github.com/ToledoEM/linXiv-web/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ToledoEM/linXiv-web/actions/workflows/ci.yml)
[![CodeQL](https://github.com/ToledoEM/linXiv-web/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/ToledoEM/linXiv-web/actions/workflows/codeql.yml)
[![Security](https://github.com/ToledoEM/linXiv-web/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/ToledoEM/linXiv-web/actions/workflows/security.yml)
[![Release](https://img.shields.io/github/v/release/ToledoEM/linXiv-web)](https://github.com/ToledoEM/linXiv-web/releases)
[![License](https://img.shields.io/github/license/ToledoEM/linXiv-web)](LICENSE)
[![Image](https://img.shields.io/badge/ghcr.io-linxiv--web-blue?logo=docker)](https://github.com/ToledoEM/linXiv-web/pkgs/container/linxiv-web)
[![linXiv](https://img.shields.io/badge/linXiv-v0.7.4-informational)](https://github.com/linxiv-dev/linXiv/releases/tag/v0.7.4)

linXiv-web is a browser UI for [linXiv](https://github.com/linxiv-dev/linXiv). You can search arXiv, OpenAlex and Crossref, add papers to a library, tag them, organize them into projects and reading lists, read and highlight their PDFs, and take notes.

It aligns with the [linxiv-dev](https://github.com/linxiv-dev) organization but has not been adopted by linXiv maintainers, and remains unofficial.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/library-dark.png">
  <img src="docs/assets/screenshots/library.png" alt="The Library page of linXiv-web">
</picture>

## Live demo

Try it at <https://linxiv-web.onrender.com> with the password `trymelinxiv-web`.

## Features

- A library table you can sort by any column, with one search box over titles, abstracts, authors, tags, notes and indexed full text.
- Paper pages with metadata lookup (Crossref, arXiv, OpenAlex, PubMed, bioRxiv), versions, notes, and a PDF reader with highlights.
- Projects and reading lists, with BibTeX, Obsidian, Zotero and `.lxproj` export.
- Adding papers by arXiv id, DOI or PDF link, BibTeX and Zotero import, and a home feed from RSS or Atom.
- Author pages and a knowledge graph of papers, authors and tags.
- Optional AI tags, summaries and metadata cleanup, with a cloud provider or a local model.
- An optional MCP server at `/mcp`, so AI agents can use your library.
- Optional accounts for several users, each with their own library, plus a shared one.

Everything is described in the [documentation](https://toledoem.github.io/linXiv-web/).

## Install (Docker)

You need Docker with Compose v2 on an `amd64` or `arm64` machine. Make a folder for the database and one for PDFs:

```sh
mkdir -p linxiv-web/data linxiv-web/pdfs
cd linxiv-web
sudo chown 1000:1000 data pdfs   # Linux only: the container runs as uid 1000
```

Create `docker-compose.yml`:

```yaml
services:
  linxiv-web:
    image: ghcr.io/toledoem/linxiv-web:0.2.0
    container_name: linxiv-web
    restart: unless-stopped
    env_file:
      - path: .env
        required: false
    ports:
      # 127.0.0.1 = this machine only. Use 0.0.0.0 to reach it from the LAN.
      - "${LINXIV_WEB_BIND:-127.0.0.1}:${LINXIV_WEB_PUBLISH_PORT:-8086}:8000"
    volumes:
      # Long syntax: a missing host directory is an error, not a silently created empty one.
      - type: bind
        source: ${LINXIV_WEB_DATA_HOST:-./data}
        target: /data
        bind:
          create_host_path: false
      - type: bind
        source: ${LINXIV_WEB_PDF_HOST:-./pdfs}
        target: /pdfs
        bind:
          create_host_path: false
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"]
      interval: 30s
      timeout: 5s
      retries: 3
```

Start it and open <http://127.0.0.1:8086>:

```sh
docker compose up -d
```

The first person to open the page sets the admin password, so do this before you publish the port to a network you don't trust. Keep `data` on a local disk, since SQLite on network or exFAT storage is unreliable; PDFs can live elsewhere. Don't point linXiv-web at a library the linXiv desktop app or `linxiv-headless` also uses.

Passwords in `.env`, HTTPS behind a reverse proxy, backups and updates are covered in [Self-hosting](https://toledoem.github.io/linXiv-web/self-hosting/). Every environment variable is listed in [Configuration](https://toledoem.github.io/linXiv-web/reference/configuration/).

## Documentation

- [User guide](https://toledoem.github.io/linXiv-web/guide/library/): library, papers, search and add, projects, settings
- [Self-hosting](https://toledoem.github.io/linXiv-web/self-hosting/) and [server administration](https://toledoem.github.io/linXiv-web/server-admin/)
- [Configuration](https://toledoem.github.io/linXiv-web/reference/configuration/) and [compatibility](https://toledoem.github.io/linXiv-web/reference/compatibility/)
- [API](https://toledoem.github.io/linXiv-web/reference/api/)
- [AI features](https://toledoem.github.io/linXiv-web/ai/) and [MCP server](https://toledoem.github.io/linXiv-web/mcp/)
- [Browser add-on](https://toledoem.github.io/linXiv-web/browser-add-on/)
- [Server scripts](https://toledoem.github.io/linXiv-web/scripts/): bulk import, bulk AI tags, tag export
- [Roadmap](https://toledoem.github.io/linXiv-web/development/roadmap/)

## Development

Everything builds and tests in Docker. See [Development](https://toledoem.github.io/linXiv-web/development/) for the build targets and the project layout, and [CONTRIBUTING.md](CONTRIBUTING.md) for branch and commit conventions.

## Use of AI

Claude refactored the frontend from [CatalogueCanvas](https://github.com/CatalogueCanvas/CatalogueCanvas) and wrote most of the documentation. All code is reviewed for safety and logic with Codacy, GitHub CodeQL and GitHub Advanced Security.

Feel free to vibe code suggestions and improvements, but you will be held accountable :-)

## License

[Apache-2.0](LICENSE). See [NOTICE](NOTICE).
