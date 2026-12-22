"""HTML report of an intraoperative session."""

from __future__ import annotations

import numpy as np
from jinja2 import Template

from .. import __version__
from ..record.intraop import STAGES
from . import constants as C
from .report import SERIES, _quality, _svg, plt

STAGE_COLORS = dict(
    zip(STAGES, ("#9aa7bd", "#c9a227", "#6a4ce2", "#257de0", "#00b894", "#f47230"), strict=True)
)

TEMPLATE = Template(
    r"""<!doctype html>
<html><head><meta charset="utf-8"><title>tremorlab intraoperative report {{ meta.patient }}</title>
<style>
body{font-family:-apple-system,Helvetica,Arial,sans-serif;margin:24px;max-width:1100px;color:#222}
h1{font-size:20px}h2{font-size:17px;margin-top:28px;border-bottom:1px solid #ccc}
table{border-collapse:collapse;font-size:12px;margin:6px 0}
td,th{border:1px solid #ddd;padding:3px 6px;text-align:right}th{background:#f3f3f3}
td.l,th.l{text-align:left}.warn{color:#b00}.off{color:#999}.note{font-size:12px;color:#666}
svg{max-width:100%;height:auto}
</style></head><body>
<h1>Intraoperative DBS tremor testing</h1>
<table>
<tr><th class="l">Patient (pseudonym)</th><td class="l">{{ meta.patient }}</td>
<th class="l">Battery</th><td class="l">{{ meta.protocol }}</td></tr>
<tr><th class="l">Tested arm</th><td class="l">{{ cfg.side }}</td>
<th class="l">Target</th><td class="l">{{ cfg.target }}</td></tr>
<tr><th class="l">Medication</th><td class="l">{{ meta.medication }}</td>
<th class="l">Main sensor</th><td class="l">{{ site or "none on the tested arm" }}</td></tr>
<tr><th class="l">Started</th><td class="l">{{ meta.started }}</td>
<th class="l">Ended</th><td class="l">{{ meta.ended or "not closed" }}</td></tr>
<tr><th class="l">Notes</th><td class="l" colspan="3">{{ meta.notes }}</td></tr>
</table>
<p class="note">Research use. Thresholds are not clinically validated. Stimulation settings were
typed in by the operator, not read from the stimulator. Tremor is 3-12 Hz gyro RMS at the main
sensor; reduction is against the latest stim-off trial of the same task, track and depth after at
least {{ "%g"|format(cfg.washout_min_s) }} s off. tremorlab {{ version }}.</p>

<h2>Session timeline</h2>
{{ timeline }}

<h2>Insertion effect</h2>
{{ insertion }}

<h2>Stimulation effect</h2>
{% if dose_fig %}{{ dose_fig }}{% endif %}
{{ doses }}
<p class="note">Core task ({{ cfg.core_task }}) only. Repeats at one amplitude are averaged.
Amplitudes are the lowest tested value that reached the reduction; * marks a reduction that was
lost again at a higher amplitude. Window: side-effect threshold minus the 50% amplitude.</p>

<h2>Side effects</h2>
{{ effects }}

<h2>Trials</h2>
{{ trials }}

{% if taps %}<h2>Tapping and hand opening</h2>
{{ taps }}{% endif %}

<h2>Data quality</h2>
{{ quality }}
</body></html>
""",
    autoescape=True,
)


def _f(v, fmt=".1f") -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "-"
    return format(v, fmt)


def _config(r) -> str:
    return f"{r['track']} {r['depth_mm']:+.1f} mm, {r['cathode']}-/{r['anode']}+"


def _pulse(r) -> str:
    return f"{r['pulse_width_us']:g} us, {r['frequency_hz']:g} Hz"


_TABLE = Template(
    """<table><tr>{% for h in head %}<th class="l">{{ h }}</th>{% endfor %}</tr>
{% for cls, row in rows %}<tr class="{{ cls }}">{% for v in row %}<td class="l">{{ v }}</td>
{% endfor %}</tr>{% endfor %}</table>""",
    autoescape=True,
)


def _table(head, rows, empty: str):
    from markupsafe import Markup

    if not rows:
        return Markup(f"<p class='note'>{empty}</p>")
    rows = [r if isinstance(r, tuple) else ("", r) for r in rows]
    return Markup(_TABLE.render(head=head, rows=rows))


def _timeline(res) -> str:
    fig, ax = plt.subplots(figsize=(8, 2.6))
    for t in res.trials:
        m = t.get("m") or {}
        x = (t["t0"] + t["t1"]) / 120
        y = m.get("gyro_rms_dps", np.nan)
        if not np.isfinite(y):
            continue
        ax.plot(
            x,
            y,
            "o" if t["accepted"] else "x",
            ms=6,
            color=STAGE_COLORS[t["stage"]],
            mfc=STAGE_COLORS[t["stage"]] if t["amplitude"] == 0 else "white",
        )
    for e in res.effects:
        ax.axvline(e["t_s"] / 60, color="#b00" if e["limiting"] else "#e5a0a0", lw=0.8)
    used = [s for s in STAGES if any(t["stage"] == s for t in res.trials)]
    for s in used:
        ax.plot([], [], "o", color=STAGE_COLORS[s], label=STAGES[s])
    if used:
        ax.legend(fontsize=7, ncol=3, loc="upper right")
    ax.set_ylim(bottom=0)
    ax.set_xlabel("min. Filled: stim off, open: stim on, x: rejected, red line: side effect")
    ax.set_ylabel("tremor RMS (deg/s)")
    return _svg(fig)


def _dose_fig(res) -> str:
    doses = [d for d in res.doses if d["curve"]]
    if not doses:
        return ""
    fig, ax = plt.subplots(figsize=(8, 3.2))
    for i, d in enumerate(doses):
        color = SERIES[i % len(SERIES)]
        a, r, _ = zip(*d["curve"], strict=True)
        ax.plot(a, r, "o-", lw=1.5, ms=5, color=color, label=_config(d))
        for e in d["effects"]:
            ax.plot(e["amplitude"], -6 - 5 * (i % 3), "v", ms=6, color=color,
                    mfc=color if e["limiting"] else "white")  # fmt: skip
    for cut in C.INTRAOP_REDUCTION_CUTS:
        ax.axhline(cut, color="0.8", lw=0.8, zorder=0)
    ax.axhline(0, color="0.6", lw=0.8, zorder=0)
    ax.set_ylim(top=105)
    ax.set_xlabel(
        f"amplitude ({doses[0]['unit']}). Triangles: side effects, filled = dose-limiting"
    )
    ax.set_ylabel("tremor reduction (%)")
    ax.legend(fontsize=7)
    return _svg(fig)


def render_intraop(res, base) -> str:
    """``res``: IntraopResult; ``base``: AnalysisResult of the same session (data quality)."""
    from markupsafe import Markup

    cuts = [f"{c:.0f}" for c in C.INTRAOP_REDUCTION_CUTS]
    doses = []
    for d in res.doses:
        amps = [_f(d[f"amp_{c}"], "g") + ("" if d[f"held_{c}"] else "*") for c in cuts]
        doses.append(
            [_config(d), _pulse(d), d["unit"], f"{d['max_tested']:g}", *amps,
             _f(d["side_effect_threshold"], "g"), _f(d["window"], "g")]
        )  # fmt: skip
    insertion = [
        [STAGES[r["stage"]], r["task"], f"T{r['pre_trial']:03d}" if r["pre_trial"] else "-",
         f"T{r['post_trial']:03d}", _f(r["pre_rms_dps"]), _f(r["post_rms_dps"]),
         _f(r["reduction_pct"], ".0f"), _f(r["log_ratio"], ".2f"), r["status"]]
        for r in res.insertion
    ]  # fmt: skip
    effects = [
        [e["effect"], "persistent" if e["persistent"] else "transient",
         "yes" if e["limiting"] else "no", _config(e), f"{e['amplitude']:g} {e['unit']}",
         f"T{e['trial']:03d}" if e["trial"] else "between trials", e["note"]]
        for e in res.effects
    ]  # fmt: skip
    trials, taps = [], []
    for t in res.trials:
        m = t.get("m") or {}
        s = t["score"] or {}
        score = f"{s['scale']} {s['item']}: {s['value']}" if s else ""
        amp = f"{t['amplitude']:g} {t['unit']}" if t["amplitude"] else "off"
        where = _config(t) + (" (corrected)" if t["corrected"] else "")
        cls = "" if t["accepted"] else "off"
        trials.append(
            (cls, [f"T{t['trial']:03d}", STAGES[t["stage"]], t["task"], where, amp,
             _f(m.get("gyro_rms_dps")), _f(m.get("peak_hz")), _f(m.get("tremor_time_pct"), ".0f"),
             _f(t["reduction_pct"], ".0f"), _f(t["log_ratio"], ".2f"),
             f"T{t['ref']:03d}" if t["ref"] else "-", t["status"], "; ".join(t["flags"]), score,
             t["note"]])
        )  # fmt: skip
        if res.kinds.get(t["task"]) == "brady_tapping":
            taps.append(
                (cls, [f"T{t['trial']:03d}", t["task"], where, amp, t["main_site"] or "-",
                 _f(m.get("tap_freq_hz"), ".2f"), _f(m.get("amp_mean_deg"), ".0f"),
                 _f(m.get("decrement_slope_pct")), _f(m.get("interval_cv"), ".2f"),
                 _f(m.get("halts"), ".0f"), m.get("quality", "no sensor")])
            )  # fmt: skip
    return TEMPLATE.render(
        meta=res.meta,
        cfg=res.meta["intraop"],
        site=res.site,
        version=__version__,
        timeline=Markup(_timeline(res)),
        insertion=_table(
            ["stage", "task", "before", "after", "RMS before (deg/s)", "RMS after", "reduction %",
             "log10 ratio", "status"], insertion, "No stim-off trial after insertion."),
        dose_fig=Markup(_dose_fig(res)),
        doses=_table(
            ["track, depth, contacts", "pulse", "unit", "max tested",
             *[f"{c}% reduction at" for c in cuts], "side-effect threshold", "window"],
            doses, "No trial with stimulation on."),
        effects=_table(
            ["effect", "duration", "dose-limiting", "track, depth, contacts", "amplitude", "trial",
             "note"], effects, "None logged."),
        trials=_table(
            ["trial", "stage", "task", "track, depth, contacts", "amplitude", "RMS (deg/s)",
             "peak Hz", "% time with tremor", "reduction %", "log10 ratio", "reference", "status",
             "flags", "score", "note"], trials, "No trials."),
        taps=_table(
            ["trial", "task", "track, depth, contacts", "amplitude", "sensor", "rate (Hz)",
             "amplitude (deg)", "decrement %/cycle", "interval CV", "halts", "quality"],
            taps, "") if taps else "",
        quality=Markup(_quality(base.quality)),
    )  # fmt: skip
