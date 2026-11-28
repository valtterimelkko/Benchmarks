# Troubleshooting

## Dashboard page is stale

1. Check timer status:

```bash
systemctl list-timers benchmarks-dashboard-update.timer
systemctl status benchmarks-dashboard-update.timer
```

2. Run the updater manually without commit:

```bash
cd /root/benchmarks
python3 -m benchmark_dashboard.update
```

3. If successful, run with commit:

```bash
python3 -m benchmark_dashboard.update --commit
```

## Most sources failed and updater refused to overwrite

This is intentional. The updater raises:

```text
Refusing to overwrite existing dashboard because fewer than 3 benchmark sources succeeded
```

This protects the last good dashboard from broad network failures or major upstream site changes.

Actions:

1. Check whether this is a network/DNS issue:

```bash
curl -I https://deepswe.datacurve.ai/
curl -I https://www.tbench.ai/leaderboard/terminal-bench/2.1
```

2. Check individual parser/source logic in `benchmark_dashboard/sources.py`.
3. Update unit tests in `tests/test_sources.py` before changing parser code.
4. Run tests and updater again.

## One source failed

Open `data/benchmarks.json` and find the benchmark with `"status": "failed"`. The `error` field should show the exception. The rendered dashboard also shows source-specific errors inside the benchmark card.

Common causes:

- HTML table columns changed.
- Next.js `__NEXT_DATA__` structure changed.
- Hugging Face dataset-server timed out.
- OSWorld moved or renamed the XLSX file.

## Site service is not reachable

Check the systemd-managed container:

```bash
systemctl status benchmarks-dashboard.service
journalctl -u benchmarks-dashboard.service -n 100 --no-pager
docker ps --filter name=benchmarks-dashboard
```

Expected route from the main Caddy container:

```text
http://benchmarks-dashboard:8766
```

Check from Caddy container:

```bash
docker exec n8n-docker-caddy-caddy-1 curl -fsS http://benchmarks-dashboard:8766/ | grep 'LLM Agent Benchmark Dashboard'
```

If this fails, confirm the dashboard container is attached to `n8n-docker-caddy_default`:

```bash
docker inspect benchmarks-dashboard --format '{{json .NetworkSettings.Networks}}'
```

## Caddy route not live

The agent deliberately does not restart Caddy. After manual reload/restart, validate:

```bash
curl -I https://benchmarks.letsautomate.work
```

If Authelia redirects to login, routing is probably working.

## Stale page / newly added content not visible

Symptom: the origin `public/index.html` contains new content but the browser
shows the old page. Cause: before 2026-07-17 the container sent no
`Cache-Control` header, so browsers applied heuristic caching from
`Last-Modified` and served the old snapshot from disk cache.

Fix for the viewer: one hard refresh (Ctrl+Shift+R / Cmd+Shift+R).

Permanent fix (deployed): the container now runs `caddy run` with
`deploy/Caddyfile`, which sets `Cache-Control: no-cache` — every visit
revalidates (cheap 304 via ETag). Verify:

```bash
docker exec n8n-docker-caddy-caddy-1 wget -S -qO /dev/null http://benchmarks-dashboard:8766/ 2>&1 | grep -i cache-control
# expected: Cache-Control: no-cache
```

If the header is missing, check the service runs the Caddyfile variant:

```bash
systemctl cat benchmarks-dashboard.service | grep deploy/Caddyfile
```

## Validating page content end-to-end (Authelia wall)

Unauthenticated requests to `https://benchmarks.letsautomate.work` get a 302 to
`auth.letsautomate.work`, and login requires the owner's password plus TOTP — so
unattended live browser validation through the public URL is blocked by design.
Validate the two halves of the path separately instead:

1. **Rendered artifact in a real browser** — serve `public/` locally and run the
   Playwright acceptance tests:

   ```bash
   python3 -m pytest tests/test_playwright_dashboard.py -q
   ```

2. **Serving path after auth** — the container bind-mounts `public/`, so query
   the exact upstream Caddy proxies to once Authelia passes:

   ```bash
   docker exec n8n-docker-caddy-caddy-1 wget -qO- http://benchmarks-dashboard:8766/ | grep -o "AA Intelligence Index"
   ```

For a genuine live check, log in via the VNC desktop browser manually and open
the public URL there.

Before manual reload, validate config syntax:

```bash
docker exec n8n-docker-caddy-caddy-1 caddy validate --config /etc/caddy/Caddyfile
```

## Weekly git push failed

Check update service logs:

```bash
journalctl -u benchmarks-dashboard-update.service -n 200 --no-pager
```

Common causes:

- GitHub SSH/auth issue.
- Remote repo renamed or unavailable.
- Network issue.
- Generated files changed but git user config missing.

Check:

```bash
cd /root/benchmarks
git remote -v
git status --short
gh auth status
ssh -T git@github.com
```

## Dependencies: regenerating the lock

`requirements.txt` is a hash-pinned lock generated from `requirements.in` with
[`uv`](https://docs.astral.sh/uv/). Do not hand-edit `requirements.txt`.

```bash
# 1. Bump a floor or add a dependency in requirements.in (and pyproject.toml).
# 2. Regenerate the lock. Never inside a shared worktree: run it in a scratch copy.
mkdir -p /tmp/deps && cp requirements.in /tmp/deps/ && cd /tmp/deps
uv pip compile requirements.in --generate-hashes --python-version 3.12 \
    --no-emit-index-url -o requirements.txt
cp requirements.txt <repo>/requirements.txt
```

Then install and test with hashes enforced:

```bash
uv pip install --require-hashes -r requirements.txt
python3 -m pytest -q
```

`tests/test_dependency_pins.py` fails if a requirement is unpinned or unhashed, if
one of the parser packages (`openpyxl`, `pyarrow`, `pandas`, `beautifulsoup4`,
`requests`) loses its explicit floor, or if the regeneration command disappears
from the lock header.

## Fetch hardening (byte caps and deadlines)

Third-party responses are streamed into a byte cap and parsed under a deadline:

- `MAX_TEXT_BYTES` (8 MiB) for HTML/JSON, `MAX_BINARY_BYTES` (64 MiB) for
  XLSX/Parquet, `MAX_METADATA_BYTES` (256 KiB) for the datasets-server metadata.
  Exceeding a cap raises `FetchTooLarge` and the source is marked `failed`.
- `SOURCE_DEADLINE_SECONDS` (180 s) per collector and `RUN_DEADLINE_SECONDS`
  (900 s) for the whole run; exceeding one raises `FetchDeadlineExceeded`.
- The Parquet URL returned by the datasets-server is validated before use: it must
  be HTTPS on a Hugging Face host, redirects are followed manually and re-validated
  per hop (max 3), credentials in the URL are refused, more than one `train`
  Parquet file is a deliberate failure, and an unexpected metadata shape fails
  closed.
- `systemd/benchmarks-dashboard-update.service` bounds the process with
  `MemoryMax=2G`, `MemoryHigh=1536M`, `CPUQuota=200%` and `TimeoutStartSec=20min`.

The bypass knobs are keyword arguments (`fetch_text(url, max_bytes=…)`,
`fetch_bytes(url, max_bytes=…)`), so tests and fixtures can use small caps.

## Updater locking and publication boundary

- The updater takes an exclusive `flock` on `.update.lock` for the whole run. A
  manual run overlapping the systemd timer run fails immediately with
  `UpdateLockedError` instead of corrupting a snapshot; the manual run then simply
  waits for the next window.
- Snapshots are written through a unique temporary file per writer and
  `os.replace()`d, so concurrent writers can never share a `.tmp` path.
- `--commit` refuses to run at all (`PushRefusedError`) when the branch has no
  upstream or carries local commits beyond it (`git rev-list --count @{u}..HEAD`
  > 0), and pushes the explicit refspec `HEAD:refs/heads/<upstream branch>`, so
  only the snapshot commit can ever be published.

## Adding parser fixes safely

1. Write or update a failing test in `tests/test_sources.py` with a small fixture for the new upstream shape.
2. Run `python3 -m pytest -q` and confirm it fails for the expected reason.
3. Fix `benchmark_dashboard/sources.py`.
4. Run tests and `python3 -m benchmark_dashboard.update`.
5. Commit and push.
