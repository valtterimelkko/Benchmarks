# Parser fixtures

Small, hand-trimmed captures of the current upstream markup for collectors whose
shapes drifted (audit finding benchmarks#3). Each file keeps the *structure* of
the real page — the Next.js flight payload chunking, the field names and a handful
of real-looking rows — but only a dozen rows and no third-party assets.

| File | Captured from | Shape |
|------|---------------|-------|
| `aa_homepage_models.html` | `https://artificialanalysis.ai/` | `self.__next_f.push` flight chunks containing `"initialData": [...]` with an `intelligenceIndex` per model |
| `aa_leaderboards_models.html` | `https://artificialanalysis.ai/leaderboards/models` | same flight encoding but `"initialModels": [...]` |
| `tbench_leaderboard.html` | `https://www.tbench.ai/leaderboard/terminal-bench/2.1` | flight chunks containing `"leaderboard": {...}` plus `"rows": [...]`; the server-rendered `<table>` has empty cells, the data is only in the payload |

Refresh them by fetching the page, extracting the flight payload
(`self.__next_f.push([1,"…"])` chunks, concatenate the JSON-decoded strings) and
re-emitting a trimmed copy. Do not commit full pages: they embed third-party
assets and grow to megabytes.
