# Benchmarks

A small, practical benchmark dashboard for people who regularly switch between LLMs and coding agents.

This project started from a very specific frustration: repeatedly doing ad hoc searches like _"which model is best on this benchmark now?"_ and then trying to translate generic leaderboard results into real work decisions. The goal here is to keep one page that updates weekly and tracks the benchmark families that are most relevant to hands-on agent use rather than abstract prestige alone.

## Why this exists

I use AI systems across several recurring workflows:

- coding agents working over real repositories
- terminal and CLI-heavy tool use
- browser research and web navigation
- desktop / computer-use tasks
- long-context reading and summarisation
- writing and style-sensitive drafting

Most public leaderboard summaries flatten these into one vague notion of “best model”. This dashboard takes a different approach:

- it focuses on a small set of benchmarks that map more closely to real tasks
- it keeps source caveats visible
- it updates automatically on a schedule
- it produces a static artifact that others can fork, adapt, or extend

If your workflow looks similar, you can use this repo as-is. If not, it is meant to be easy to fork and reshape around your own benchmark mix.

## What it tracks

The current dashboard includes:

1. **DeepSWE** — long-horizon software engineering agents
2. **AA Intelligence Index** — Artificial Analysis' composite of 9 independently-run evaluations (reasoning, knowledge, agentic, coding, long-context)
3. **GDPval-AA** — agentic professional work across real deliverables
4. **Artificial Analysis Agentic Index** — composite agentic capability across GDPval-AA v2 and τ³-Banking
5. **Terminal-Bench** — shell, terminal, and tool-use tasks
6. **BrowseComp** — browser/web research tasks
7. **OSWorld-Verified** — desktop/computer-use agents
8. **LongBench v2** — long-context retrieval and reasoning
9. **LMArena Text Style Control** — human preference proxy for writing/style

These were chosen because they say more about the kinds of work I actually do than the most easily optimised headline benchmarks.

## Repository structure

```text
benchmark_dashboard/   Python package for fetching, parsing, and rendering
data/                  Normalised benchmark snapshot JSON
public/                Rendered static dashboard
systemd/               Example service and timer units
docs/                  Sources, deployment notes, troubleshooting, maintainer docs
scripts/               Small helper scripts
tests/                 Parser/render regression tests
```

## How it works

```text
weekly timer
  -> fetch benchmark sources
  -> parse and normalise rows (see docs/SOURCES.md)
  -> write data/benchmarks.json
  -> render public/index.html
  -> optionally commit updated snapshots
```

The output is a simple static dashboard, so the repo is easy to self-host behind any static web server.

**Robustness:** responses are streamed into a byte cap and each source runs under a 180 s deadline (900 s for the whole run; see [`docs/TROUBLESHOOTING.md#fetch-hardening-byte-caps-and-deadlines`](docs/TROUBLESHOOTING.md#fetch-hardening-byte-caps-and-deadlines)). `benchmark_dashboard.update` refuses to overwrite an existing dashboard if fewer than **3** sources succeed — a transient upstream outage cannot clobber a good dashboard with mostly-empty output. Each collector runs independently; one source failing does not abort the update. See [`docs/SOURCES.md`](docs/SOURCES.md) and [`docs/MAINTAINER-RUNBOOK.md`](docs/MAINTAINER-RUNBOOK.md#robustness-behaviour).

**Schema:** every parser returns `BenchmarkRow` (`rank`, `model`, `organization`, `score`, `score_unit`, `date`, `metadata`) and every collector returns `BenchmarkSnapshot` (`id`, `name`, `category`, `source_url`, `status` `ok`/`failed`, `rows`, `warning`/`error`). Normalised rows are persisted to `data/benchmarks.json` — see [`docs/SOURCES.md#normalised-row-schema`](docs/SOURCES.md#normalised-row-schema) and `benchmark_dashboard/models.py`.

## Quick start

Install dependencies (hash-pinned lock, generated from `requirements.in`):

```bash
uv pip install --require-hashes -r requirements.txt
# or, without uv: pip install --require-hashes -r requirements.txt
```

To change a dependency, edit `requirements.in` (and `pyproject.toml`) and regenerate the
lock — the command is in [`docs/TROUBLESHOOTING.md#dependencies-regenerating-the-lock`](docs/TROUBLESHOOTING.md#dependencies-regenerating-the-lock).

Run tests:

```bash
python3 -m pytest -q
```

Fetch sources and rebuild the dashboard once:

```bash
python3 -m benchmark_dashboard.update
```

Serve the generated site locally:

```bash
python3 -m benchmark_dashboard.server --host 127.0.0.1 --port 8766
```

### Public fork — 60-second quickstart

Fork this repo, then:

```bash
git clone https://github.com/<you>/Benchmarks.git
cd Benchmarks
pip install --require-hashes -r requirements.txt
python3 -m benchmark_dashboard.update   # writes data/benchmarks.json + public/index.html
python3 -m benchmark_dashboard.server --host 127.0.0.1 --port 8766  # open http://127.0.0.1:8766
```

No secrets, no Auth, no infrastructure required — the committed `data/benchmarks.json` and `public/index.html` are a portable static snapshot. To automate weekly refreshes, wire the helper in `scripts/update_and_commit.sh` to cron or systemd (see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) and [`systemd/`](systemd/)).

### Helper scripts

| Script | Purpose |
|--------|---------|
| [`scripts/update_and_commit.sh`](scripts/update_and_commit.sh) | `python3 -m benchmark_dashboard.update --commit` — fetch, render, commit + push if changed |
| [`scripts/serve_local.sh`](scripts/serve_local.sh) | `python3 -m benchmark_dashboard.server --host 172.18.0.1 --port 8766` — dev serve (private-setup host) |
| `python3 -m benchmark_dashboard.update` | One-off fetch + render (no commit) |
| `python3 -m benchmark_dashboard.update --commit` | Fetch + render + git commit/push of `data/` and `public/` |
| `python3 -m benchmark_dashboard.server` | Tiny stdlib static server for `public/` |

## Documentation map

- [`docs/SOURCES.md`](docs/SOURCES.md) — where each benchmark comes from and how parsing works
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — common parser/source failures
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — example deployment notes
- [`docs/MAINTAINER-RUNBOOK.md`](docs/MAINTAINER-RUNBOOK.md) — maintainer-oriented operational notes from the original private setup

## Notes for public users

This repository was originally built for a private self-hosted setup, so some docs still include environment-specific examples. Those are best treated as implementation references rather than required architecture.

## License

MIT
