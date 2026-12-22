import Foundation

private func esc(_ s: String) -> String {
    s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
        .replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\"", with: "&quot;")
}

private func table(_ head: [String], _ rows: [[String]], off: Set<Int> = [], empty: String) -> String {
    if rows.isEmpty { return "<p class=\"note\">\(esc(empty))</p>" }
    let h = head.map { "<th>\(esc($0))</th>" }.joined()
    let b = rows.enumerated().map { i, r in
        "<tr\(off.contains(i) ? " class=\"off\"" : "")>" + r.map { "<td>\(esc($0))</td>" }.joined() + "</tr>"
    }
    return "<div class=\"scroll\"><table><tr>\(h)</tr>\(b.joined(separator: "\n"))</table></div>"
}

private let colors = ["#2a78d6", "#1baa7a", "#c98500", "#8a4fd0", "#d64545", "#00838f"]

/// Small line chart as inline SVG.
private struct Chart {
    struct Series {
        var name: String
        var points: [(Double, Double)]
        var line = true
        var filled: [Bool]? = nil
        var color: Int
    }
    var xLabel: String, yLabel: String
    var series: [Series]
    var x: (Double, Double), y: (Double, Double)
    var guides: [Double] = []
    var verticals: [(Double, Bool)] = []

    static func ticks(_ lo: Double, _ hi: Double) -> [Double] {
        let raw = (hi - lo) / 5
        guard raw > 0, raw.isFinite else { return [lo] }
        let p = pow(10, floor(log10(raw)))
        let step = [1, 2, 5, 10].map { $0 * p }.first { $0 >= raw } ?? 10 * p
        return Array(stride(from: (lo / step).rounded(.up) * step, through: hi + 1e-9, by: step))
    }

    var svg: String {
        let (w, h, l, b, t) = (760.0, 280.0, 60.0, 44.0, 24.0)
        func sx(_ v: Double) -> String { fixed(l + (v - x.0) / (x.1 - x.0) * (w - l - 12)) }
        func sy(_ v: Double) -> String { fixed(h - b - (v - y.0) / (y.1 - y.0) * (h - b - t)) }
        let (x0, x1, y0, y1) = (sx(x.0), sx(x.1), sy(y.0), sy(y.1))
        var s = "<svg viewBox=\"0 0 760 280\" font-family=\"-apple-system,Helvetica\" font-size=\"11\">"
        for v in Self.ticks(y.0, y.1) {
            s += "<line x1=\"\(x0)\" x2=\"\(x1)\" y1=\"\(sy(v))\" y2=\"\(sy(v))\" stroke=\"#e6e6e6\"/>"
            s += "<text x=\"54\" y=\"\(sy(v))\" dy=\"4\" text-anchor=\"end\">\(number(v))</text>"
        }
        for v in Self.ticks(x.0, x.1) {
            s += "<text x=\"\(sx(v))\" y=\"\(h - b + 15)\" text-anchor=\"middle\">\(number(v))</text>"
        }
        for v in guides {
            s += "<line x1=\"\(x0)\" x2=\"\(x1)\" y1=\"\(sy(v))\" y2=\"\(sy(v))\" stroke=\"#888\" stroke-dasharray=\"4 3\"/>"
        }
        for (v, strong) in verticals {
            s += "<line x1=\"\(sx(v))\" x2=\"\(sx(v))\" y1=\"\(y0)\" y2=\"\(y1)\" stroke=\"\(strong ? "#b00" : "#e5a0a0")\"/>"
        }
        s += "<line x1=\"\(x0)\" x2=\"\(x1)\" y1=\"\(y0)\" y2=\"\(y0)\" stroke=\"#444\"/>"
        var lx = l + 6
        for r in series {
            let c = colors[r.color % colors.count]
            let pts = r.points.filter { $0.0.isFinite && $0.1.isFinite && $0.0 >= x.0 && $0.0 <= x.1 }
            if r.line {
                s += "<polyline fill=\"none\" stroke=\"\(c)\" stroke-width=\"1.6\" points=\""
                s += pts.map { "\(sx($0.0)),\(sy($0.1))" }.joined(separator: " ") + "\"/>"
            }
            if let f = r.filled {
                for (p, on) in zip(r.points, f) where p.1.isFinite {
                    s += "<circle cx=\"\(sx(p.0))\" cy=\"\(sy(p.1))\" r=\"4\" stroke=\"\(c)\" stroke-width=\"1.5\" fill=\"\(on ? c : "#fff")\"/>"
                }
            }
            s += "<circle cx=\"\(fixed(lx))\" cy=\"10\" r=\"4\" fill=\"\(c)\"/><text x=\"\(fixed(lx + 8))\" y=\"14\">\(esc(r.name))</text>"
            lx += 22 + 6.2 * Double(r.name.count)
        }
        s += "<text x=\"\((l + w) / 2)\" y=\"\(h - 6)\" text-anchor=\"middle\">\(esc(xLabel))</text>"
        s += "<text transform=\"translate(12 \((h - b + t) / 2)) rotate(-90)\" text-anchor=\"middle\">\(esc(yLabel))</text>"
        return s + "</svg>"
    }
}

private func page(_ title: String, _ meta: SessionMeta, _ facts: [(String, String)], _ body: String) -> String {
    let sim = meta.simulated ? "<p class=\"warn\">Simulated data (\(esc(meta.port))). No patient was measured.</p>" : ""
    let rows = (facts + [("Started", meta.started), ("Ended", meta.ended.isEmpty ? "not closed" : meta.ended), ("Notes", meta.notes)])
        .map { "<tr><th>\(esc($0.0))</th><td>\(esc($0.1))</td></tr>" }.joined()
    return """
        <!doctype html><html><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>\(esc(title)) \(esc(meta.patient))</title><style>
        body{font-family:-apple-system,Helvetica,Arial,sans-serif;margin:24px;max-width:1100px;color:#222;background:#fff}
        h1{font-size:22px}h2{font-size:18px;margin-top:28px;border-bottom:1px solid #ccc}h3{font-size:15px}
        table{border-collapse:collapse;font-size:13px;margin:6px 0}
        td,th{border:1px solid #ddd;padding:4px 7px;text-align:left}th{background:#f3f3f3}
        .off{color:#999}.note{font-size:13px;color:#666}.warn{color:#b00;font-weight:600}
        .scroll{overflow-x:auto}svg{width:100%;max-width:760px;height:auto}
        </style></head><body><h1>\(esc(title))</h1>\(sim)<table>\(rows)</table>
        <p class="note">Research use. Thresholds are engineering defaults, not clinically validated.
        tremorlab \(coreVersion).</p>
        \(body)</body></html>
        """
}

private func csv(_ rows: [[String]]) -> String {
    rows.map { r in
        r.map { v in
            v.contains(where: { ",\"\n".contains($0) })
                ? "\"" + v.replacingOccurrences(of: "\"", with: "\"\"") + "\"" : v
        }.joined(separator: ",")
    }.joined(separator: "\n") + "\n"
}
private func raw(_ v: Double?) -> String { v.map { $0.isFinite ? "\($0)" : "" } ?? "" }

private func timedReport(_ r: TimedResult) -> (html: String, csv: String) {
    let meta = r.session.meta
    var body = "", rows = [["run", "task", "analysis", "accepted", "sensor_id", "site", "metric", "value"]]
    for run in r.runs {
        let len = (run.t1 ?? run.t0) - run.t0
        body += "<h2>\(run.id). \(esc(run.task.title))\(run.rejected ? " (rejected)" : "")</h2>"
        body += "<p class=\"note\">\(esc(run.task.prompt)) \(fixed(len)) s.</p>"
        let tremor = run.metrics.filter { $0.tremor != nil }
        if !tremor.isEmpty {
            body += table(
                ["site", "peak (Hz)", "RMS (deg/s)", "rotation p-p (deg)", "accel RMS (g)",
                 "% time with tremor", "stability index (Hz)", "peak SNR (dB)", "valid data (%)"],
                tremor.map {
                    let m = $0.tremor!
                    return [$0.site, m.present ? fixed(m.gyroPeak.freq, 2) : "no tremor", fixed(m.gyroRmsDps),
                        fixed(m.amplitudePpDeg, 2), fixed(m.accRmsG, 4), fixed(m.tremorTimePct, 0),
                        fixed(m.stabilityIndexHz, 2), fixed(m.gyroPeak.snrDb), fixed($0.validPct, 0)]
                }, empty: "")
            let shown = Array(tremor.prefix(6).enumerated())
            let top = shown.flatMap { zip($1.tremor!.psdGyro.f, $1.tremor!.psdGyro.p).filter { $0.0 <= 15 }.map(\.1) }.max() ?? 1
            body += Chart(
                xLabel: "Hz", yLabel: "gyro PSD ((deg/s)²/Hz)",
                series: shown.map { i, m in
                    .init(name: m.site, points: Array(zip(m.tremor!.psdGyro.f, m.tremor!.psdGyro.p)), color: i)
                }, x: (0, 15), y: (0, max(top * 1.05, 1e-6))
            ).svg
        }
        let taps = run.metrics.filter { $0.tapping != nil }
        if !taps.isEmpty {
            body += table(
                ["site", "taps", "rate (Hz)", "amplitude (deg)", "decrement (%/cycle)", "last/first third",
                 "interval CV", "halts", "peak velocity (deg/s)"],
                taps.map {
                    let m = $0.tapping!
                    return [$0.site, fixed(m.count, 0), fixed(m.freqHz, 2), fixed(m.amplitudeDeg), fixed(m.decrementPct),
                        fixed(m.lastFirstRatio, 2), fixed(m.intervalCv, 2), fixed(m.halts, 0), fixed(m.peakVelDps, 0)]
                }, empty: "")
        }
        if run.metrics.isEmpty { body += "<p class=\"note\">No measures: under 2 s of data.</p>" }
        if run.task.analysis == .gait {
            body += "<p class=\"note\">Gait is recorded here but analysed on the Mac (tremorlab import-ipad).</p>"
        }
        for m in run.metrics {
            var v: [(String, Double)] = [("rate_hz", m.rateHz), ("gaps", Double(m.nGaps)), ("valid_data_pct", m.validPct)]
            if let t = m.tremor {
                v += [("gyro_peak_hz", t.gyroPeak.freq), ("gyro_peak_snr_db", t.gyroPeak.snrDb),
                    ("gyro_peak_half_width_hz", t.gyroPeak.halfWidth), ("gyro_peak_power_ratio", t.gyroPeak.ratio),
                    ("gyro_band_rms_dps", t.gyroRmsDps), ("tremor_amplitude_pp_deg", t.amplitudePpDeg),
                    ("acc_peak_hz", t.accPeakHz), ("acc_band_rms_g", t.accRmsG),
                    ("tremor_stability_index_hz", t.stabilityIndexHz), ("spectral_entropy", t.entropy),
                    ("dyskinesia_band_fraction", t.dyskinesiaFraction), ("tremor_present", t.present ? 1 : 0),
                    ("tremor_time_pct", t.tremorTimePct), ("tremor_rms_p90_dps", t.rmsP90Dps),
                    ("tremor_freq_sd_hz", t.freqSdHz)]
            }
            if let t = m.tapping {
                v += [("tap_count", t.count), ("tap_freq_hz", t.freqHz), ("amp_mean_deg", t.amplitudeDeg),
                    ("decrement_slope_pct", t.decrementPct), ("amp_last_first_ratio", t.lastFirstRatio),
                    ("interval_cv", t.intervalCv), ("halts", t.halts), ("peak_vel_dps", t.peakVelDps)]
            }
            rows += v.map {
                ["\(run.id)", run.task.name, run.task.analysis.rawValue, "\(!run.rejected)", "\(m.node)", m.site, $0.0, raw($0.1)]
            }
        }
    }
    let marks = r.events.filter { $0.kind == "marker" }
    if !marks.isEmpty {
        body += "<h2>Markers</h2>" + table(["time (s)", "task"], marks.map { [fixed($0.t_s), pretty($0.task)] }, empty: "")
    }
    let dbs = meta.dbs + (meta.dbs_settings.isEmpty ? "" : ", " + meta.dbs_settings)
    let facts = [("Patient (pseudonym)", meta.patient), ("Protocol", meta.protocol), ("Medication", meta.medication), ("DBS", dbs)]
    return (page("Tremor report", meta, facts, body), csv(rows))
}

private func intraopReport(_ r: IntraopResult) -> (html: String, csv: String) {
    let stages = Stage.allCases.filter { s in r.trials.contains { $0.stage == s } }
    let shown = r.trials.filter { $0.metrics?.gyroRmsDps.isFinite == true }
    let end = max(r.trials.map(\.t1).max() ?? 60, r.effects.map(\.t).max() ?? 0) / 60
    let top = shown.map { $0.metrics!.gyroRmsDps }.max() ?? 1
    let timeline = Chart(
        xLabel: "min. Filled: stim off, open: stim on, red line: side effect", yLabel: "tremor RMS (deg/s)",
        series: stages.enumerated().map { i, s in
            let t = shown.filter { $0.stage == s && $0.accepted }
            return .init(
                name: s.title, points: t.map { (($0.t0 + $0.t1) / 120, $0.metrics!.gyroRmsDps) }, line: false,
                filled: t.map { !$0.stim.on }, color: i)
        }, x: (0, max(end * 1.03, 0.1)), y: (0, top * 1.1),
        verticals: r.effects.map { ($0.t / 60, $0.limiting) }
    ).svg
    let curves = r.doses.filter { !$0.curve.isEmpty }
    let low = min(0, curves.flatMap(\.curve).map(\.reduction).min() ?? 0)
    let dose = curves.isEmpty ? "" : Chart(
        xLabel: "amplitude (\(curves[0].stim.unit))", yLabel: "tremor reduction (%)",
        series: curves.enumerated().map { i, d in
            .init(name: "\(d.stim.place) mm, \(d.stim.contacts)", points: d.curve.map { ($0.amplitude, $0.reduction) },
                filled: d.curve.map { _ in true }, color: i)
        }, x: (0, (curves.map(\.maxTested).max() ?? 1) + 0.5), y: (low, 105), guides: C.intraopReductionCuts
    ).svg
    let place = { (s: Stim) in "\(s.place) mm, \(s.contacts)" }
    var body = "<p class=\"note\">Stimulation settings were typed in by the operator, not read from the stimulator. "
    body += "Tremor is 3-12 Hz gyro RMS at the main sensor. Reduction is against the latest stim-off trial of the same "
    body += "task, track and depth after at least \(number(r.cfg.washout_min_s)) s off.</p>"
    body += "<h2>Session timeline</h2>" + timeline + "<h2>Insertion effect</h2>"
    body += table(
        ["stage", "task", "before", "after", "RMS before (deg/s)", "RMS after", "reduction (%)", "status"],
        r.insertion.map {
            [$0.stage.title, pretty($0.task), $0.pre?.tag ?? "-", $0.post.tag, fixed($0.pre?.metrics?.gyroRmsDps),
                fixed($0.post.metrics?.gyroRmsDps), fixed($0.reductionPct, 0), $0.status]
        }, empty: "No stim-off trial after insertion.")
    body += "<h2>Stimulation effect</h2>" + dose
    body += table(
        ["track, depth, contacts", "pulse", "max tested"] + C.intraopReductionCuts.map { "\(number($0))% reduction at" }
            + ["side-effect threshold", "window"],
        r.doses.map { d in
            [place(d.stim), d.pulse, "\(number(d.maxTested)) \(d.stim.unit)"]
                + d.thresholds.map { number($0.amplitude) + ($0.held || $0.amplitude.isNaN ? "" : "*") }
                + [number(d.sideEffectThreshold), number(d.window)]
        }, empty: "No trial with stimulation on.")
    body += "<p class=\"note\">Core task (\(esc(pretty(r.cfg.core_task)))) only. Repeats at one amplitude are averaged. "
    body += "* marks a reduction that was lost again at a higher amplitude. Window: side-effect threshold minus the 50% amplitude.</p>"
    body += "<h2>Side effects</h2>" + table(
        ["effect", "duration", "dose-limiting", "track, depth, contacts", "amplitude", "trial"],
        r.effects.map {
            [$0.effect, $0.persistent ? "persistent" : "transient", $0.limiting ? "yes" : "no", place($0.stim),
                $0.stim.amplitudeText, $0.trial.map { String(format: "T%03d", $0) } ?? "between trials"]
        }, empty: "None logged.")
    body += "<h2>Trials</h2>" + table(
        ["trial", "stage", "task", "track, depth, contacts", "amplitude", "RMS (deg/s)", "peak (Hz)", "% time with tremor",
         "reduction (%)", "reference", "status", "flags", "score"],
        r.trials.map { t in
            [t.tag, t.stage.title, pretty(t.task), place(t.stim) + (t.corrected ? " (corrected)" : ""), t.stim.amplitudeText,
                fixed(t.metrics?.gyroRmsDps), fixed(t.metrics?.peakHz), fixed(t.metrics?.tremorTimePct, 0),
                fixed(t.reductionPct, 0), t.reference.map { String(format: "T%03d", $0) } ?? "-", t.status,
                t.flags.joined(separator: "; "), t.score.map { "\($0.scale) \($0.item): \(number($0.value))" } ?? ""]
        }, off: Set(r.trials.indices.filter { !r.trials[$0].accepted }), empty: "No trials.")
    let taps = r.trials.filter { $0.metrics?.tapping != nil }
    if !taps.isEmpty {
        body += "<h2>Tapping and hand opening</h2>" + table(
            ["trial", "task", "amplitude", "rate (Hz)", "excursion (deg)", "decrement (%/cycle)", "interval CV", "halts"],
            taps.map {
                let m = $0.metrics!.tapping!
                return [$0.tag, pretty($0.task), $0.stim.amplitudeText, fixed(m.freqHz, 2), fixed(m.amplitudeDeg, 0),
                    fixed(m.decrementPct), fixed(m.intervalCv, 2), fixed(m.halts, 0)]
            }, empty: "")
    }
    let facts = [
        ("Patient (pseudonym)", r.meta.patient), ("Battery", r.meta.protocol), ("Tested arm", r.cfg.side.rawValue),
        ("Target", r.cfg.target), ("Medication", r.meta.medication), ("Main sensor", r.site ?? "none on the tested arm"),
    ]
    var rows = [["trial", "task", "side", "stage", "t0", "t1", "target", "track", "depth_mm", "cathode", "anode",
        "amplitude", "unit", "pulse_width_us", "frequency_hz", "site", "status", "reference_trial", "reduction_pct",
        "log10_ratio", "flags", "gyro_rms_dps", "acc_rms_g", "peak_hz", "tremor_time_pct", "valid_data_pct",
        "tap_freq_hz", "amp_mean_deg", "decrement_slope_pct", "since_off_s", "settings_corrected", "side_effects",
        "score_scale", "score_item", "score_value"]]
    for t in r.trials {
        let m = t.metrics, s = t.stim
        let se = r.effects.filter { $0.trial == t.trial }
            .map { "\($0.effect) (\($0.persistent ? "persistent" : "transient"))" }
        var row: [String] = ["\(t.trial)", t.task, t.side, t.stage.rawValue, "\(t.t0)", "\(t.t1)"]
        row += [s.target, s.track, "\(s.depth_mm)", s.cathode, s.anode, "\(s.amplitude)", s.unit]
        row += ["\(s.pulse_width_us)", "\(s.frequency_hz)", (m?.tapping != nil ? r.tapSite : r.site) ?? ""]
        row += [t.status, t.reference.map { "\($0)" } ?? "", raw(t.reductionPct), raw(t.logRatio)]
        row.append(t.flags.joined(separator: "; "))
        let numbers: [Double?] = [
            m?.gyroRmsDps, m?.accRmsG, m?.peakHz, m?.tremorTimePct, m?.validPct, m?.tapping?.freqHz,
            m?.tapping?.amplitudeDeg, m?.tapping?.decrementPct, t.sinceOff,
        ]
        row += numbers.map(raw)
        row += ["\(t.corrected)", se.joined(separator: "; "), t.score?.scale ?? "", t.score?.item ?? ""]
        row.append(raw(t.score?.value))
        rows.append(row)
    }
    return (page("Intraoperative DBS tremor testing", r.meta, facts, body), csv(rows))
}

/// Analyse a session and write report.html and the CSV next to the data. Can take seconds.
@discardableResult
public func writeReport(_ dir: URL) throws -> URL {
    let s = try StoredSession(dir: dir)
    let (html, table): (String, String)
    let name: String
    if let r = try IntraopResult(s) {
        (html, table) = intraopReport(r)
        name = "trials.csv"
    } else {
        (html, table) = timedReport(try TimedResult(s))
        name = "metrics.csv"
    }
    try table.write(to: dir.appendingPathComponent(name), atomically: true, encoding: .utf8)
    try html.write(to: s.reportURL, atomically: true, encoding: .utf8)
    return s.reportURL
}
