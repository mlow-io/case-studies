"""Build the case-studies site from src/*.html templates and the raw data in data/.

Charts are generated as inline SVG straight from the committed benchmark files,
so every figure on the site can be traced back to a number in data/.

    python3 build.py        # writes index.html and studies/*.html

Standard library only.
"""

from __future__ import annotations

import csv
import html
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
SRC = ROOT / "src"

# ---------------------------------------------------------------- chart kit

W, H = 720, 360
PAD = dict(l=64, r=150, t=24, b=52)


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    span = hi - lo or 1
    step = 10 ** math.floor(math.log10(span / n))
    for m in (1, 2, 2.5, 5, 10):
        if span / (step * m) <= n:
            step *= m
            break
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 0.001:
        if v >= lo - step * 0.001:
            ticks.append(round(v, 10))
        v += step
    return ticks


def fmt(v: float) -> str:
    if abs(v) >= 100:
        return f"{v:,.0f}"
    if abs(v) >= 10:
        return f"{v:.0f}" if float(v).is_integer() else f"{v:.1f}"
    return f"{v:g}"


class Frame:
    """Linear x/y scales plus the axis and grid furniture shared by every chart."""

    def __init__(self, xdom, ydom, xticks=None, yticks=None, xlabel="", ylabel="",
                 width=W, height=H, pad=None, xfmt=fmt, yfmt=fmt):
        self.w, self.h = width, height
        self.p = dict(PAD, **(pad or {}))
        self.xdom, self.ydom = xdom, ydom
        self.xticks = xticks if xticks is not None else nice_ticks(*xdom)
        self.yticks = yticks if yticks is not None else nice_ticks(*ydom)
        self.xlabel, self.ylabel = xlabel, ylabel
        self.xfmt, self.yfmt = xfmt, yfmt

    def x(self, v):
        a, b = self.xdom
        return self.p["l"] + (v - a) / (b - a) * (self.w - self.p["l"] - self.p["r"])

    def y(self, v):
        a, b = self.ydom
        return self.h - self.p["b"] - (v - a) / (b - a) * (self.h - self.p["t"] - self.p["b"])

    def axes(self) -> str:
        out = []
        x0, x1 = self.p["l"], self.w - self.p["r"]
        for t in self.yticks:
            yy = self.y(t)
            out.append(f'<line class="grid" x1="{x0}" x2="{x1}" y1="{yy:.1f}" y2="{yy:.1f}"/>')
            out.append(f'<text class="tick" x="{x0 - 8}" y="{yy + 4:.1f}" text-anchor="end">{esc(self.yfmt(t))}</text>')
        yb = self.h - self.p["b"]
        out.append(f'<line class="axis" x1="{x0}" x2="{x1}" y1="{yb}" y2="{yb}"/>')
        for t in self.xticks:
            xx = self.x(t)
            out.append(f'<text class="tick" x="{xx:.1f}" y="{yb + 18}" text-anchor="middle">{esc(self.xfmt(t))}</text>')
        if self.xlabel:
            out.append(f'<text class="label" x="{(x0 + x1) / 2:.1f}" y="{self.h - 10}" text-anchor="middle">{esc(self.xlabel)}</text>')
        if self.ylabel:
            out.append(f'<text class="label" x="{x0}" y="{self.p["t"] - 10}" text-anchor="start">{esc(self.ylabel)}</text>')
        return "\n".join(out)

    def svg(self, body: str, title: str) -> str:
        return (f'<svg class="chart" viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{esc(title)}">'
                f'<title>{esc(title)}</title>{self.axes()}{body}</svg>')


def figure(svg: str, caption: str, table: str, legend: str = "") -> str:
    return (f'<figure class="viz">{legend}<div class="scroll">{svg}</div>'
            f'<figcaption>{caption}</figcaption>'
            f'<details><summary>Show the numbers</summary>{table}</details></figure>')


def legend(items: list[tuple[str, str, str]]) -> str:
    """items: (label, css color var, shape) where shape is 'line', 'dot' or 'ring'."""
    parts = []
    for label, color, shape in items:
        sw = {"line": f'<span class="sw line" style="--c:var({color})"></span>',
              "dot": f'<span class="sw dot" style="--c:var({color})"></span>',
              "ring": f'<span class="sw ring" style="--c:var({color})"></span>'}[shape]
        parts.append(f"<li>{sw}{esc(label)}</li>")
    return f'<ul class="legend">{"".join(parts)}</ul>'


def table(headers: list[str], rows: list[list], num_from: int = 1) -> str:
    th = "".join(f'<th{" class=num" if i >= num_from else ""}>{esc(h)}</th>' for i, h in enumerate(headers))
    trs = []
    for r in rows:
        tds = "".join(f'<td{" class=num" if i >= num_from else ""}>{esc(c)}</td>' for i, c in enumerate(r))
        trs.append(f"<tr>{tds}</tr>")
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'


def line_series(f: Frame, name: str, color: str, pts: list[tuple[float, float]], tip, label_dy=0) -> str:
    d = " ".join(f"{'M' if i == 0 else 'L'}{f.x(x):.1f},{f.y(y):.1f}" for i, (x, y) in enumerate(pts))
    out = [f'<path class="series" d="{d}" style="--c:var({color})"/>']
    for x, y in pts:
        out.append(f'<g class="pt" style="--c:var({color})"><circle class="hit" cx="{f.x(x):.1f}" cy="{f.y(y):.1f}" r="12"/>'
                   f'<circle class="mark" cx="{f.x(x):.1f}" cy="{f.y(y):.1f}" r="4"/><title>{esc(tip(x, y))}</title></g>')
    lx, ly = pts[-1]
    out.append(f'<text class="direct" x="{f.x(lx) + 10:.1f}" y="{f.y(ly) + 4 + label_dy:.1f}">{esc(name)}</text>')
    return "\n".join(out)


def spread_labels(f: Frame, ends: dict[str, float], gap: float = 15) -> dict[str, float]:
    """Return a y-offset per series so end-of-line labels sit at least `gap` px apart."""
    items = sorted(((f.y(v), k) for k, v in ends.items()))
    placed = []
    for y, k in items:
        if placed and y < placed[-1][0] + gap:
            y = placed[-1][0] + gap
        placed.append([y, k])
    # Shift the stack back up if it ran past the plot bottom.
    overflow = placed[-1][0] - (f.h - f.p["b"])
    if overflow > 0:
        for item in placed:
            item[0] -= overflow
    return {k: y - f.y(ends[k]) for y, k in placed}


# ---------------------------------------------------------------- study 1: SQLite vector split

QUERY_LABELS = {
    "category_counts": "Category counts (full scan)",
    "duplicate_groups": "Duplicate grouping on phash",
    "metadata_scan": "Metadata listing, all rows",
    "grid_page": "Category grid page (indexed)",
    "reclassify_25pct": "Reclassify 25% of rows",
    "load_all_vectors": "Load every vector",
}


def study_sqlite() -> dict[str, str]:
    runs = [json.loads((DATA / "sqlite-vector-split" / f"vector_split_37813rows_run{i}.json").read_text()) for i in (1, 2)]
    order = list(QUERY_LABELS)
    speed = {q: [r["layouts"]["inline"]["queries_ms"][q]["median"] / r["layouts"]["split"]["queries_ms"][q]["median"]
                 for r in runs] for q in order}

    row_h = 44
    height = 60 + row_h * len(order) + 20
    f = Frame((0.5, 3.5), (0, 1), xticks=[0.5, 1, 1.5, 2, 2.5, 3, 3.5], yticks=[], width=W, height=height,
              pad=dict(l=230, r=40, t=30, b=48), xlabel="Speedup (inline time ÷ side-table time; right of 1× is faster)",
              xfmt=lambda v: f"{v:g}×")
    body = []
    x1 = f.x(1)
    body.append(f'<line class="ref" x1="{x1:.1f}" x2="{x1:.1f}" y1="{f.p["t"] - 6}" y2="{height - f.p["b"]}"/>')
    body.append(f'<text class="tick" x="{x1 + 6:.1f}" y="{f.p["t"] - 10}">no change</text>')
    for i, q in enumerate(order):
        cy = f.p["t"] + 12 + i * row_h
        a, b = speed[q]
        lo, hi = min(a, b), max(a, b)
        body.append(f'<text class="rowlabel" x="{f.p["l"] - 14}" y="{cy + 4}" text-anchor="end">{esc(QUERY_LABELS[q])}</text>')
        body.append(f'<line class="range" x1="{f.x(lo):.1f}" x2="{f.x(hi):.1f}" y1="{cy}" y2="{cy}" style="--c:var(--s1)"/>')
        for run_i, v in sorted(enumerate((a, b)), key=lambda iv: -iv[0]):  # ring under dot when they overlap
            cls = "mark" if run_i == 0 else "mark ring"
            r = 4 if run_i == 0 else 7
            ms = [runs[run_i]["layouts"][k]["queries_ms"][q]["median"] for k in ("inline", "split")]
            tip = f"{QUERY_LABELS[q]}, run {run_i + 1}: {ms[0]:.1f} ms → {ms[1]:.1f} ms ({v:.2f}×)"
            body.append(f'<g class="pt" style="--c:var(--s1)"><circle class="hit" cx="{f.x(v):.1f}" cy="{cy}" r="12"/>'
                        f'<circle class="{cls}" cx="{f.x(v):.1f}" cy="{cy}" r="{r}"/><title>{esc(tip)}</title></g>')
    svg = f.svg("\n".join(body), "Speedup per query, two benchmark runs")

    rows = []
    for q in order:
        r1, r2 = runs[0]["layouts"], runs[1]["layouts"]
        rows.append([QUERY_LABELS[q],
                     f'{r1["inline"]["queries_ms"][q]["median"]:.1f} / {r2["inline"]["queries_ms"][q]["median"]:.1f}',
                     f'{r1["split"]["queries_ms"][q]["median"]:.1f} / {r2["split"]["queries_ms"][q]["median"]:.1f}',
                     f"{speed[q][0]:.2f}× / {speed[q][1]:.2f}×"])
    tbl = table(["Query", "Inline ms (run 1 / 2)", "Side table ms (run 1 / 2)", "Speedup (run 1 / 2)"], rows)
    lg = legend([("Run 1 median", "--s1", "dot"), ("Run 2 median", "--s1", "ring")])
    fig = figure(svg, "Median of 9 timed runs per query, per layout. 37,813 synthetic rows, "
                      "fresh connection per run, default 2 MB page cache. Hover a dot for the raw times.", tbl, lg)

    a, b = runs[0]["layouts"]["inline"], runs[0]["layouts"]["split"]
    stats = (f'<div class="stats">'
             f'<div class="stat"><span class="k">images b-tree pages</span><span class="v">{a["btree_pages"]["images"]:,} → {b["btree_pages"]["images"]:,}</span><span class="n">4.0× fewer pages to scan</span></div>'
             f'<div class="stat"><span class="k">Database file</span><span class="v">{a["file_mb"]:.0f} → {b["file_mb"]:.0f} MB</span><span class="n">bigger, not smaller (see costs)</span></div>'
             f'<div class="stat"><span class="k">Vectors migrated</span><span class="v">37,813</span><span class="n">in place, on startup</span></div>'
             f'</div>')
    m = runs[0]["machine"]
    machine = f'{m["platform"]}, Python {m["python"]}, SQLite {m["sqlite"]}'
    return {"chart:speedup": fig, "stats:storage": stats, "text:machine": esc(machine)}


# ---------------------------------------------------------------- study 2: Swift TaskPriority × energy

PRIOS = [("background", "--s1"), ("utility", "--s2"), ("medium", "--s3"), ("userInitiated", "--s4")]
TASKS = [1, 2, 4, 6, 8, 10]


def read_csv(p: Path) -> list[dict]:
    with p.open() as fh:
        return list(csv.DictReader(fh))


def cell(rows, prio, tasks, col):
    for r in rows:
        if r["priority"] == prio and int(r["tasks"]) == tasks:
            return float(r[col]) if r[col] else float("nan")
    raise KeyError((prio, tasks))


def study_priority() -> dict[str, str]:
    base = DATA / "swift-taskpriority-energy"
    lat = {k: read_csv(base / f"run-{k}" / "latency_summary.csv") for k in "ab"}
    acc = {k: read_csv(base / f"run-{k}" / "accounting_summary.csv") for k in "ab"}
    out = {}

    # Chart 1: single-job latency vs task count, per priority (run A).
    f = Frame((0.5, 10.5), (0, 350), xticks=TASKS, yticks=[0, 50, 100, 150, 200, 250, 300, 350],
              xlabel="Child tasks in the TaskGroup (total work held constant)", ylabel="Median latency per job (ms)")
    body = []
    nudge = spread_labels(f, {p: cell(lat["a"], p, 10, "wall_ms_med") for p, _ in PRIOS})
    for p, c in PRIOS:
        pts = [(t, cell(lat["a"], p, t, "wall_ms_med")) for t in TASKS]
        body.append(line_series(f, p, c, pts, lambda x, y, p=p: f"{p}, {x} tasks: {y:.1f} ms", label_dy=nudge[p]))
    svg = f.svg("\n".join(body), "Latency per job by task count and priority")
    rows = [[p] + [f'{cell(lat["a"], p, t, "wall_ms_med"):.1f} ({cell(lat["b"], p, t, "wall_ms_med"):.1f})' for t in TASKS]
            for p, _ in PRIOS]
    tbl = table(["Priority"] + [f"{t} tasks" for t in TASKS], rows)
    out["chart:latency"] = figure(svg, "Median of 20 interleaved trials per cell, run A. "
                                       "The table shows run B in parentheses (started warm).", tbl,
                                  legend([(p, c, "line") for p, c in PRIOS]))

    # Chart 2: P-core share of CPU time vs task count, per priority (run A).
    f = Frame((0.5, 10.5), (0, 100), xticks=TASKS, yticks=[0, 25, 50, 75, 100],
              xlabel="Child tasks in the TaskGroup", ylabel="Share of CPU time on performance cores (%)",
              yfmt=lambda v: f"{v:g}%")
    body = []
    nudge = spread_labels(f, {p: 100 * cell(acc["a"], p, 10, "p_time_share_med") for p, _ in PRIOS})
    for p, c in PRIOS:
        pts = [(t, 100 * cell(acc["a"], p, t, "p_time_share_med")) for t in TASKS]
        body.append(line_series(f, p, c, pts, lambda x, y, p=p: f"{p}, {x} tasks: {y:.0f}% on P-cores", label_dy=nudge[p]))
    svg = f.svg("\n".join(body), "Share of CPU time on performance cores")
    rows = [[p] + [f'{100 * cell(acc["a"], p, t, "p_time_share_med"):.0f}%' for t in TASKS] for p, _ in PRIOS]
    tbl = table(["Priority"] + [f"{t} tasks" for t in TASKS], rows)
    out["chart:pshare"] = figure(svg, "Kernel Recount accounting (RUSAGE_INFO_V6), 1-second regions, run A. "
                                      "utility tracks medium and userInitiated; only background leaves the P-cores.", tbl,
                                 legend([(p, c, "line") for p, c in PRIOS]))

    # Chart 3: throughput vs energy per job, all 24 configurations (run A).
    f = Frame((0, 50), (0, 250), xticks=[0, 10, 20, 30, 40, 50], yticks=[0, 50, 100, 150, 200, 250],
              xlabel="Throughput (jobs per second; right is faster)", ylabel="Energy per job (mJ; lower is cheaper)",
              pad=dict(r=40))
    body = []
    groups = [("background (efficiency cores only)", "--s1", ["background"]),
              ("utility / medium / userInitiated", "--neutral", ["utility", "medium", "userInitiated"])]
    rows = []
    for label, c, members in groups:
        for p in members:
            for t in TASKS:
                x, y = cell(acc["a"], p, t, "throughput_jobs_s_med"), cell(acc["a"], p, t, "j_per_job_mj_med")
                w = cell(acc["a"], p, t, "watts_w_med")
                rows.append([f"{p} · {t}t", f"{x:.1f}", f"{y:.1f}", f"{w:.2f}"])
                body.append(f'<g class="pt" style="--c:var({c})"><circle class="hit" cx="{f.x(x):.1f}" cy="{f.y(y):.1f}" r="12"/>'
                            f'<circle class="mark halo" cx="{f.x(x):.1f}" cy="{f.y(y):.1f}" r="5"/>'
                            f'<title>{esc(f"{p}, {t} tasks: {x:.1f} jobs/s, {y:.1f} mJ/job, {w:.2f} W")}</title></g>')
    # Annotations sit in empty space with a leader line to their point.
    for p, t, text, lx, ly, anchor in [("medium", 8, "fastest: medium · 8 tasks", 44, 40, "end"),
                                       ("background", 1, "cheapest: background · 1 task", 4, 85, "start")]:
        x, y = cell(acc["a"], p, t, "throughput_jobs_s_med"), cell(acc["a"], p, t, "j_per_job_mj_med")
        tx, ty = f.x(lx), f.y(ly)
        body.append(f'<line class="leader" x1="{f.x(x):.1f}" y1="{f.y(y) + (7 if ly < y else -7):.1f}" '
                    f'x2="{tx + (-4 if anchor == "end" else 4):.1f}" y2="{ty + (-12 if ly < y else 4):.1f}"/>')
        body.append(f'<text class="annot" x="{tx:.1f}" y="{ty + (0 if ly < y else 14):.1f}" text-anchor="{anchor}">{esc(text)}</text>')
    svg = f.svg("\n".join(body), "Throughput against energy per job for all 24 configurations")
    tbl = table(["Configuration", "Jobs/s", "mJ/job", "Watts"], rows)
    out["chart:pareto"] = figure(svg, "Each dot is one priority × task-count configuration (run A, medians). "
                                      "Hover for exact values.", tbl,
                                 legend([(g[0], g[1], "dot") for g in groups]))

    # Chart 4: energy per job split by cluster, one bar per configuration (run A).
    # E-cluster energy is total minus P-cluster energy, so the two parts always sum to the total.
    configs = [(p, t) for p, _ in PRIOS for t in (1, 4, 8, 10)]
    row_h = 24
    height = 40 + row_h * len(configs) + 56
    f = Frame((0, 250), (0, 1), xticks=[0, 50, 100, 150, 200, 250], yticks=[], height=height,
              pad=dict(l=150, r=90, t=16, b=48), xlabel="Energy per job (mJ)")
    body, rows = [], []
    for i, (p, t) in enumerate(configs):
        cy = f.p["t"] + 8 + i * row_h
        pe, ee = cell(acc["a"], p, t, "j_p_per_job_mj_med"), cell(acc["a"], p, t, "j_e_per_job_mj_med")
        tot = cell(acc["a"], p, t, "j_per_job_mj_med")
        x0, xp, xe = f.x(0), f.x(pe), f.x(pe + ee)
        body.append(f'<text class="rowlabel" x="{f.p["l"] - 10}" y="{cy + 13}" text-anchor="end">{esc(f"{p} · {t}t")}</text>')
        tip = f"{p}, {t} tasks: {tot:.1f} mJ per job ({pe:.1f} P-cluster, {ee:.1f} E-cluster)"
        if pe > 0.5:
            body.append(f'<g class="pt" style="--c:var(--neutral)"><rect class="bar" x="{x0:.1f}" y="{cy + 2}" width="{max(xp - x0 - 1, 1):.1f}" height="16" rx="3"/><title>{esc(tip)}</title></g>')
        if ee > 0.5:
            body.append(f'<g class="pt" style="--c:var(--s1)"><rect class="bar" x="{xp + (1 if pe > 0.5 else 0):.1f}" y="{cy + 2}" width="{max(xe - xp - 1, 1):.1f}" height="16" rx="3"/><title>{esc(tip)}</title></g>')
        body.append(f'<text class="tick" x="{xe + 6:.1f}" y="{cy + 14}">{tot:.0f}</text>')
        rows.append([f"{p} · {t}t", f"{pe:.1f}", f"{ee:.1f}", f"{tot:.1f}"])
    svg = f.svg("\n".join(body), "Energy per job split into P-cluster and E-cluster")
    out["chart:energy-split"] = figure(
        svg, "Kernel Recount energy per completed job, run A medians. E-cluster energy is derived as total minus P-cluster, "
             "so the segments always add up to the total; median parts can differ slightly from the median total.",
        table(["Configuration", "P-cluster mJ", "E-cluster mJ", "Total mJ"], rows),
        legend([("P-cluster (performance cores)", "--neutral", "dot"), ("E-cluster (efficiency cores)", "--s1", "dot")]))

    m = json.loads((base / "run-a" / "machine.json").read_text())
    out["text:machine"] = esc(f'{m["brand"]}, {m["p_cores"]} P-cores + {m["e_cores"]} E-cores, {m["os_version"].replace("Version", "macOS")}')
    return out


# ---------------------------------------------------------------- page assembly

# ---------------------------------------------------------------- study 3: resize loop order

VARIANTS = [("A", "original: columns-first + Int64", "--s1"),
            ("B", "loop order only (columns-first)", "--s2"),
            ("C", "arithmetic only (Int64)", "--s3")]


def study_resize() -> dict[str, str]:
    runs = [json.loads((DATA / "resize-loop-order" / f"run{i}.json").read_text()) for i in (1, 2)]
    out = {}

    def rel(run, size_i, v):
        s = run["sizes"][size_i]["variants"]
        return s[v]["ms_median"] / s["D"]["ms_median"]

    # Refuse to plot single-thread cells that mostly ran off the performance cores:
    # that would mix a core-type change into a loop-order comparison.
    for ri, r in enumerate(runs, 1):
        for s in r["sizes"]:
            for v, d in s["variants"].items():
                if d["p_time_share_median"] < 0.9:
                    raise SystemExit(f"run{ri} {s['width']}x{s['height']} {v}: median P-core share "
                                     f"{d['p_time_share_median']:.2f} < 0.90; rerun on a quiet machine")

    # Chart 1: slowdown vs the shipped version, by source image size (single thread).
    sizes = runs[0]["sizes"]
    mbs = [s["source_mb"] for s in sizes]
    f = Frame((0, 85), (1.0, 1.5), xticks=[0, 20, 40, 60, 80], yticks=[1.0, 1.1, 1.2, 1.3, 1.4, 1.5],
              xlabel="Source image size (MB of RGB pixels)", ylabel="Time relative to the shipped version (1× = shipped)",
              yfmt=lambda v: f"{v:.1f}×", pad=dict(r=210))
    body = []
    l2 = f.x(16)
    body.append(f'<line class="ref" x1="{l2:.1f}" x2="{l2:.1f}" y1="{f.p["t"]}" y2="{f.h - f.p["b"]}"/>')
    body.append(f'<text class="annot" x="{l2 + 6:.1f}" y="{f.p["t"] + 12}">16 MB L2</text>')
    ends = {name: rel(runs[0], len(sizes) - 1, v) for v, name, _ in VARIANTS}
    nudge = spread_labels(f, ends)
    for v, name, c in VARIANTS:
        pts = [(mb, rel(runs[0], i, v)) for i, mb in enumerate(mbs)]
        body.append(line_series(f, name, c, pts, lambda x, y, v=v: f"{v}: {y:.2f}× the shipped time at {x:.1f} MB", label_dy=nudge[name]))
    svg = f.svg("\n".join(body), "Slowdown versus the shipped version by image size, one thread")
    rows = []
    for i, s in enumerate(sizes):
        d = [r["sizes"][i]["variants"] for r in runs]
        rows.append([f'{s["width"]}×{s["height"]}', f'{s["source_mb"]:.1f}',
                     *[f'{d[0][v]["ms_median"]:.2f} / {d[1][v]["ms_median"]:.2f}' for v in "ABCD"]])
    tbl = table(["Size", "MB", "A ms (run 1 / 2)", "B ms", "C ms", "D (shipped) ms"], rows)
    out["chart:sizes"] = figure(svg, "Horizontal resize pass to 224 px wide, one thread, median of 15 interleaved trials per cell (run 1). "
                                     "All four versions produce byte-identical output at every size.", tbl,
                                legend([(name, c, "line") for _, name, c in VARIANTS]))

    # Chart 2: slowdown vs shipped, by number of concurrent workers.
    conc = runs[0]["concurrency"]
    ws = [c["workers"] for c in conc]

    def relc(run, i, v):
        s = run["concurrency"][i]["variants"]
        return s[v]["wall_ms_median"] / s["D"]["wall_ms_median"]

    f = Frame((0, 9), (1.0, 1.8), xticks=ws, yticks=[1.0, 1.2, 1.4, 1.6, 1.8],
              xlabel="Resizes running at once (each on its own 4032×3024 image)",
              ylabel="Time relative to the shipped version (1× = shipped)", yfmt=lambda v: f"{v:.1f}×", pad=dict(r=210))
    body = []
    ends = {name: relc(runs[0], len(conc) - 1, v) for v, name, _ in VARIANTS}
    nudge = spread_labels(f, ends)
    for v, name, c in VARIANTS:
        pts = [(w, relc(runs[0], i, v)) for i, w in enumerate(ws)]
        body.append(line_series(f, name, c, pts, lambda x, y, v=v: f"{v}: {y:.2f}× the shipped time with {x} workers", label_dy=nudge[name]))
    svg = f.svg("\n".join(body), "Slowdown versus the shipped version by number of concurrent workers")
    rows = []
    for i, c in enumerate(conc):
        d = [r["concurrency"][i]["variants"] for r in runs]
        rows.append([str(c["workers"]), *[f'{d[0][v]["ms_per_image_median"]:.2f} / {d[1][v]["ms_per_image_median"]:.2f}' for v in "ABCD"]])
    tbl = table(["Workers", "A ms/image (run 1 / 2)", "B", "C", "D (shipped)"], rows)
    out["chart:concurrency"] = figure(svg, "Wall time for all workers divided by the number of images, median of 15 interleaved rounds (run 1). "
                                           "The table shows both runs.", tbl,
                                      legend([(name, c, "line") for _, name, c in VARIANTS]))

    c4 = [r["concurrency"][1]["variants"] for r in runs]
    out["stats:resize"] = (
        '<div class="stats">'
        f'<div class="stat"><span class="k">4 workers, ms per image</span><span class="v">{c4[0]["A"]["ms_per_image_median"]:.1f} → {c4[0]["D"]["ms_per_image_median"]:.1f}</span><span class="n">original → shipped</span></div>'
        f'<div class="stat"><span class="k">Loop order alone, 4 workers</span><span class="v">{relc(runs[0], 1, "B"):.2f}×</span><span class="n">vs {rel(runs[0], 3, "B"):.2f}× on one thread</span></div>'
        f'<div class="stat"><span class="k">Int64 → Int32 alone</span><span class="v">{relc(runs[0], 1, "C"):.2f}×</span><span class="n">about the same at every width</span></div>'
        '</div>')
    m = runs[0]
    out["text:machine"] = esc(f'{m["cpu"]}, {m["os"].replace("Version", "macOS")}, on battery power, low-power mode off')
    return out


STUDIES = [
    ("sqlite-vector-split", study_sqlite),
    ("swift-taskpriority-energy", study_priority),
    ("resize-loop-order", study_resize),
]


def render(template: str, slots: dict[str, str]) -> str:
    def sub(m):
        key = m.group(1)
        if key not in slots:
            raise KeyError(f"template slot {key!r} has no generator")
        return slots[key]
    return re.sub(r"<!--\s*([a-z]+:[a-z0-9-]+)\s*-->", sub, template)


def main() -> None:
    layout = (SRC / "_layout.html").read_text()
    for slug, gen in STUDIES:
        body = render((SRC / f"{slug}.html").read_text(), gen())
        title = re.search(r"<h1>(.*?)</h1>", body, re.S).group(1)
        page = layout.replace("{{title}}", re.sub("<[^>]+>", "", title)).replace("{{root}}", "../").replace("{{body}}", body)
        (ROOT / "studies").mkdir(exist_ok=True)
        (ROOT / "studies" / f"{slug}.html").write_text(page)
        print(f"wrote studies/{slug}.html")
    index = (SRC / "index.html").read_text()
    (ROOT / "index.html").write_text(layout.replace("{{title}}", "Case studies").replace("{{root}}", "").replace("{{body}}", index))
    print("wrote index.html")


if __name__ == "__main__":
    main()
