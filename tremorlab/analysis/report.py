"""HTML report with inline SVG figures (matplotlib, Agg)."""

from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from jinja2 import Template  # noqa: E402

from .. import __version__  # noqa: E402

# fixed order, safe for colour-blind readers; the GUI uses the same list
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")

TEMPLATE = Template(r"""<!doctype html>
<html><head><meta charset="utf-8"><title>tremorlab report {{ meta.patient }}</title>
<style>
body{font-family:-apple-system,Helvetica,Arial,sans-serif;margin:24px;max-width:1100px;color:#222}
h1{font-size:20px}h2{font-size:17px;margin-top:28px;border-bottom:1px solid #ccc}
h3{font-size:14px;margin-bottom:4px}
table{border-collapse:collapse;font-size:12px;margin:6px 0}
td,th{border:1px solid #ddd;padding:3px 6px;text-align:right}th{background:#f3f3f3}
td.l,th.l{text-align:left}.warn{color:#b00}.note{font-size:12px;color:#666}
svg{max-width:100%;height:auto}
@media print{h2{page-break-before:auto}}
</style></head><body>
<h1>tremorlab session report</h1>
<table>
<tr><th class="l">Patient (pseudonym)</th><td class="l">{{ meta.patient }}</td>
<th class="l">Protocol</th><td class="l">{{ meta.protocol }}</td></tr>
<tr><th class="l">Medication</th><td class="l">{{ meta.medication }}</td>
<th class="l">DBS</th><td class="l">{{ meta.dbs }} {{ meta.dbs_settings }}</td></tr>
<tr><th class="l">Started</th><td class="l">{{ meta.started }}</td>
<th class="l">Ended</th><td class="l">{{ meta.ended }}</td></tr>
<tr><th class="l">Notes</th><td class="l" colspan="3">{{ meta.notes }}</td></tr>
</table>
<p class="note">Thresholds and flags use placeholder constants (analysis/constants.py) and are not
clinically validated. tremorlab {{ version }}.</p>

<h2>Protocol timeline</h2>
{{ timeline|safe }}

{% for task in tasks %}
<h2>{{ task.name }} <span class="note">({{ task.kind }})</span></h2>
{% if task.psd %}{{ task.psd|safe }}{% endif %}
{% if task.course %}{{ task.course|safe }}{% endif %}
{% if task.coh %}{{ task.coh|safe }}{% endif %}
{{ task.table|safe }}
{% endfor %}

<h2>Data quality</h2>
{{ quality|safe }}
</body></html>
""")


def _svg(fig) -> str:
    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight")
    plt.close(fig)
    s = buf.getvalue()
    return s[s.find("<svg") :]


def _psd_fig(psd: dict) -> str:
    fig, ax = plt.subplots(figsize=(8, 2.8))
    for i, (site, (f, p)) in enumerate(psd.items()):
        if len(f):
            ax.semilogy(f, p + 1e-12, lw=1.5, color=SERIES[i % len(SERIES)], label=site)
    ax.set_xlim(0, 20)
    ax.set_xlabel("Hz")
    ax.set_ylabel("gyro PSD (deg/s)^2/Hz")
    ax.axvspan(3, 12, color="0.92", zorder=0)
    ax.legend(fontsize=7, ncol=3)
    return _svg(fig)


def _course_fig(course: dict) -> str:
    """Tremor strength and frequency over time, as two stacked panels sharing the time axis."""
    if not any(len(c["t"]) > 1 for c in course.values()):
        return ""
    fig, (a, b) = plt.subplots(2, 1, figsize=(8, 3.6), sharex=True)
    for i, (site, c) in enumerate(course.items()):
        color = SERIES[i % len(SERIES)]
        a.plot(c["t"], c["rms"], lw=1.5, color=color, label=site)
        b.plot(c["t"], c["freq"], ".", ms=5, color=color)
    a.set_ylabel("RMS deg/s")
    a.set_ylim(bottom=0)
    a.legend(fontsize=7, ncol=3)
    b.set_ylabel("tremor Hz")
    b.set_ylim(3, 12)
    b.set_xlabel("session time (s); frequency shown only where tremor was detected")
    return _svg(fig)


def _coh_fig(coh: dict) -> str:
    fig, ax = plt.subplots(figsize=(8, 2.2))
    for name, (f, c) in coh.items():
        if len(f):
            ax.plot(f, c, lw=1, label=name)
    ax.set_xlim(0, 20)
    ax.set_ylim(0, 1)
    ax.set_xlabel("Hz")
    ax.set_ylabel("coherence")
    ax.legend(fontsize=7)
    return _svg(fig)


def _timeline(windows, events) -> str:
    if not windows:
        return "<p>No task events.</p>"
    fig, ax = plt.subplots(figsize=(8, 0.4 + 0.25 * len(windows)))
    for i, (name, t0, t1) in enumerate(windows):
        ax.barh(i, t1 - t0, left=t0, color="#8ab", edgecolor="k", lw=0.5)
        ax.text(t0 + 0.3, i, name, va="center", fontsize=7)
    for e in events:
        if e["kind"] == "marker":
            ax.axvline(e["t_s"], color="r", lw=0.8)
    ax.set_yticks([])
    ax.invert_yaxis()
    ax.set_xlabel("s")
    return _svg(fig)


def _fmt(v) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "-"
    return f"{v:.3g}"


def _table(df) -> str:
    if df.empty:
        return "<p class='note'>No metrics.</p>"
    wide = df.pivot_table(
        index="metric", columns="site", values="value", aggfunc="first", sort=False
    )
    units = df.groupby("metric", sort=False)["unit"].first()
    head = "".join(f"<th>{c}</th>" for c in wide.columns)
    body = ""
    for m, r in wide.iterrows():
        body += f"<tr><td class='l'>{m}</td><td class='l'>{units.get(m, '')}</td>"
        body += "".join(f"<td>{_fmt(v)}</td>" for v in r.to_numpy()) + "</tr>"
    return f"<table><tr><th class='l'>metric</th><th class='l'>unit</th>{head}</tr>{body}</table>"


def _quality(q) -> str:
    rows = ""
    for _, r in q.iterrows():
        cls = " class='warn'" if r["rate_hz"] < 90 or r["gaps"] > 0 else ""
        rows += (
            f"<tr{cls}><td>{r['sensor_id']}</td><td class='l'>{r['site']}</td>"
            f"<td>{r['samples']}</td>"
            f"<td>{r['duration_s']}</td><td>{r['rate_hz']}</td><td>{r['gaps']}</td>"
            f"<td>{r['partial_samples']}</td></tr>"
        )
    return (
        "<table><tr><th>id</th><th class='l'>site</th><th>samples</th><th>s</th><th>Hz</th>"
        f"<th>gaps &gt;3T</th><th>partial</th></tr>{rows}</table>"
    )


def render_report(res) -> str:
    tasks = []
    for name, _t0, _t1 in res.windows:
        sub = res.metrics[res.metrics["task"] == name]
        kind = sub["analysis"].iloc[0] if len(sub) else ""
        tasks.append(
            {
                "name": name,
                "kind": kind,
                "psd": _psd_fig(res.psd[name]) if name in res.psd else "",
                "course": _course_fig(res.course.get(name, {})),
                "coh": _coh_fig(res.coh[name]) if res.coh.get(name) else "",
                "table": _table(sub),
            }
        )
    return TEMPLATE.render(
        meta=res.meta,
        version=__version__,
        tasks=tasks,
        timeline=_timeline(res.windows, res.events),
        quality=_quality(res.quality),
    )
