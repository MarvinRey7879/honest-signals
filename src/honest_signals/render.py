"""Terminal output.

``render_*`` functions are pure: they build a plain-text string and print
nothing. ``print_*`` functions send that to the terminal, using rich for colour
and alignment when it is installed and falling back to the plain text otherwise.
"""

from __future__ import annotations

from collections.abc import Sequence

from .analyze import PatternStats
from .models import Report, Signal
from .stats import Verdict

__all__ = [
    "render_report",
    "render_leaderboard",
    "print_report",
    "print_leaderboard",
    "summary_line",
    "WALD_FOOTNOTE",
    "NO_BASELINE_FOOTNOTE",
]

try:  # pragma: no cover - trivial import branch
    from rich.console import Console
    from rich.table import Table

    _HAS_RICH = True
except ImportError:  # pragma: no cover
    _HAS_RICH = False

_VERDICT_LABEL = {
    Verdict.BEATS_BASELINE: "BEATS BASELINE",
    Verdict.TRAILS_BASELINE: "TRAILS BASELINE",
    Verdict.NO_EDGE: "NO EDGE",
    Verdict.NO_BASELINE: "NO BASELINE",
    Verdict.NO_DATA: "NO DATA",
}

_VERDICT_STYLE = {
    Verdict.BEATS_BASELINE: "bold green",
    Verdict.TRAILS_BASELINE: "bold red",
    Verdict.NO_EDGE: "yellow",
    Verdict.NO_BASELINE: "cyan",
    Verdict.NO_DATA: "dim",
}

WALD_FOOTNOTE = (
    "* lift interval is the independent-sample Wald half-width. Pooled market data is "
    "clustered (same-day occurrences across tickers are one move, not many), so the "
    "true interval is wider -- about 2.1x at the median on daily stocks. A verdict "
    "resting on a starred interval is optimistic."
)

NO_BASELINE_FOOTNOTE = (
    "NO BASELINE: the response carried a backtest but no pattern-free baseline for that "
    "cell, so the pattern's own contribution could not be measured. This is an open "
    "question, not a finding -- and it is deliberately not answered by falling back on a "
    "50% reference, which would misread every pattern in a drifting market."
)

_HEADERS = [
    "Ticker",
    "Pattern",
    "Dir",
    "Bars",
    "Hit rate",
    "Baseline",
    "Lift",
    "Lift 95% CI",
    "n",
    "Verdict",
]
_LB_HEADERS = [
    "Pattern",
    "Dir",
    "Hit rate",
    "Baseline",
    "Lift",
    "Lift 95% CI",
    "n",
    "Firing",
    "Verdict",
]
_RIGHT = {"Bars", "n", "Firing"}


def _fmt_rate(rate: float | None) -> str:
    return f"{rate:.1%}" if rate is not None else "-"


def _fmt_lift(item: Signal | PatternStats) -> str:
    """The pattern's own contribution, in percentage points."""
    pp = item.lift_pp
    return f"{pp:+.1f}pp" if pp is not None else "-"


def _fmt_lift_ci(item: Signal | PatternStats) -> str:
    """Half-width on the lift, starred when it rests on the too-narrow Wald form."""
    lift = item.lift
    if lift is None:
        return "-"
    star = "" if lift.is_clustered else "*"
    return f"+/-{lift.ci95_pp:.1f}pp{star}"


def _fmt_n(n: int) -> str:
    return f"{n:,}" if n else "-"


def _signal_cells(s: Signal) -> list[str]:
    return [
        s.ticker,
        s.pattern,
        s.direction[:4],
        str(s.bars_ago),
        _fmt_rate(s.hit_rate),
        _fmt_rate(s.baseline),
        _fmt_lift(s),
        _fmt_lift_ci(s),
        _fmt_n(s.sample_size),
        _VERDICT_LABEL[s.verdict],
    ]


def _row_cells(r: PatternStats) -> list[str]:
    return [
        r.pattern,
        r.direction[:4],
        _fmt_rate(r.hit_rate),
        _fmt_rate(r.baseline),
        _fmt_lift(r),
        _fmt_lift_ci(r),
        _fmt_n(r.sample_size),
        str(r.occurrences),
        _VERDICT_LABEL[r.verdict],
    ]


def _footnotes(items: Sequence[Signal] | Sequence[PatternStats]) -> list[str]:
    """Caveats that apply to the rows actually shown, in reading order."""
    notes = []
    if any(item.lift is not None and not item.lift.is_clustered for item in items):
        notes.append(WALD_FOOTNOTE)
    if any(item.verdict is Verdict.NO_BASELINE for item in items):
        notes.append(NO_BASELINE_FOOTNOTE)
    return notes


def _title(report: Report) -> str:
    title = f"Watchlist signals - timeframe {report.timeframe}"
    if report.within_bars is not None:
        title += f", completed within {report.within_bars} bars"
    return title


def summary_line(report: Report) -> str:
    """One sentence describing how many signals actually beat their baseline."""
    counts = report.counts
    total = len(report.signals)
    if total == 0:
        return "No patterns detected in the selected window."
    unmeasured = counts["no_baseline"] + counts["no_data"]
    return (
        f"{total} signals firing: {counts['beats_baseline']} beat their baseline, "
        f"{counts['trails_baseline']} trail it, {counts['no_edge']} show no edge over it, "
        f"{unmeasured} could not be measured."
    )


def _select(report: Report, limit: int | None) -> list[Signal]:
    signals = report.ranked()
    return signals[:limit] if limit is not None else signals


def render_report(report: Report, limit: int | None = None, show_disclaimer: bool = True) -> str:
    """Build the plain-text watchlist table. Prints nothing."""
    selected = _select(report, limit)
    lines = [_title(report), ""]
    lines += _plain_table(_HEADERS, [_signal_cells(s) for s in selected])
    lines += ["", summary_line(report)]
    for note in _footnotes(selected):
        lines += ["", note]
    if report.errors:
        lines += ["", "Errors:"]
        lines += [f"  {ticker}: {msg}" for ticker, msg in report.errors.items()]
    if show_disclaimer and report.disclaimer:
        lines += ["", report.disclaimer]
    return "\n".join(lines)


def render_leaderboard(rows: Sequence[PatternStats]) -> str:
    """Build the plain-text pattern leaderboard. Prints nothing."""
    if not rows:
        return "No patterns detected."
    lines = ["Pattern track record", ""]
    lines += _plain_table(_LB_HEADERS, [_row_cells(r) for r in rows])
    for note in _footnotes(rows):
        lines += ["", note]
    return "\n".join(lines)


def print_report(report: Report, limit: int | None = None, show_disclaimer: bool = True) -> None:
    """Print the watchlist report, styled when rich is available."""
    if not _HAS_RICH:
        print(render_report(report, limit=limit, show_disclaimer=show_disclaimer))
        return

    selected = _select(report, limit)
    console = Console()
    table = Table(title=_title(report), title_justify="left", header_style="bold")
    for header in _HEADERS:
        table.add_column(
            header,
            justify="right" if header in _RIGHT else "left",
            overflow="fold",
            no_wrap=False,
        )
    for signal in selected:
        cells = _signal_cells(signal)
        cells[-1] = f"[{_VERDICT_STYLE[signal.verdict]}]{cells[-1]}[/]"
        table.add_row(*cells)
    console.print(table)
    console.print(summary_line(report))
    for note in _footnotes(selected):
        console.print(note, style="dim")

    if report.errors:
        console.print("Errors:", style="red")
        for ticker, msg in report.errors.items():
            console.print(f"  {ticker}: {msg}", style="red")

    if show_disclaimer and report.disclaimer:
        console.print()
        console.print(report.disclaimer, style="dim")


def print_leaderboard(rows: Sequence[PatternStats]) -> None:
    """Print the pattern leaderboard, styled when rich is available."""
    if not _HAS_RICH:
        print(render_leaderboard(rows))
        return
    if not rows:
        print("No patterns detected.")
        return

    console = Console()
    table = Table(title="Pattern track record", title_justify="left", header_style="bold")
    for header in _LB_HEADERS:
        table.add_column(
            header,
            justify="right" if header in _RIGHT else "left",
            overflow="fold",
            no_wrap=False,
        )
    for row in rows:
        cells = _row_cells(row)
        cells[-1] = f"[{_VERDICT_STYLE[row.verdict]}]{cells[-1]}[/]"
        table.add_row(*cells)
    console.print(table)
    for note in _footnotes(rows):
        console.print(note, style="dim")


def _plain_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def line(cells: Sequence[str]) -> str:
        out = []
        for i, cell in enumerate(cells):
            out.append(cell.rjust(widths[i]) if headers[i] in _RIGHT else cell.ljust(widths[i]))
        return "  ".join(out).rstrip()

    return [line(headers), "  ".join("-" * w for w in widths)] + [line(r) for r in rows]
