# case-studies

Engineering case studies from my own projects: what changed, what it cost, and how to reproduce it.

**Site:** https://mlow-io.github.io/case-studies/

| Study | Stack | Result |
|---|---|---|
| [Moving embeddings out of the hot table](https://mlow-io.github.io/case-studies/studies/sqlite-vector-split.html) | Python, SQLite | 4× fewer pages, 2–3× faster metadata scans, about 10% slower vector loads, bigger file |
| [Fastest isn't cheapest: Swift TaskPriority on Apple Silicon](https://mlow-io.github.io/case-studies/studies/swift-taskpriority-energy.html) | Swift 6, kernel energy accounting | The fastest configuration uses 2.8× more energy per job; only `.background` leaves the P-cores |
| [Columns first: a resize loop that only hurt under load](https://mlow-io.github.io/case-studies/studies/resize-loop-order.html) | Swift, cache behavior, CPU counters | Column-first loop added 1.3× on one core and 1.8× with 4 workers; arithmetic was under 10% |

## How it's built

Charts aren't drawn by hand. `build.py` (Python standard library only) reads the raw benchmark results in `data/` and writes static HTML with inline SVG charts and data tables:

```bash
python3 build.py     # regenerates index.html and studies/*.html from src/ and data/
```

- `src/`: page text, with `<!--chart:…-->` slots that `build.py` fills in
- `data/`: raw results exactly as the benchmarks wrote them
- `assets/style.css`: one stylesheet, light and dark

## Ground rules

- Every number on a page traces back to a file in `data/`.
- A change measured after the fact is labelled as a reproduction, with both dates.
- Costs and regressions are reported next to wins.
