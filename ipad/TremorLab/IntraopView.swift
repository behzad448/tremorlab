import Charts
import SwiftUI
import TremorCore

/// Awake DBS testing. Settings are typed in by the operator; nothing here talks to the
/// stimulator.
struct IntraopView: View {
    @Environment(AppModel.self) private var model
    @State private var battery = ProtocolSpec.batteries[0].name
    @State private var side: Side?
    @State private var target = ""
    @State private var sheet: Sheet?
    @State private var confirmStop = false

    enum Sheet: Identifiable {
        case settings
        case trial(Int)
        var id: String { if case .trial(let n) = self { "\(n)" } else { "settings" } }
    }

    var body: some View {
        let e = model.engine
        if e.active, let r = e.intraop {
            running(e, r)
        } else if e.active {
            Notice(text: "A timed session is running.", button: "Go to Record", tab: .record)
        } else {
            setup(e)
        }
    }

    // MARK: before

    private func setup(_ e: Engine) -> some View {
        let spec = ProtocolSpec.named(battery)!
        let targets = spec.intraop!.targets
        let place = targets.contains(target) ? target : targets[0]
        return Columns(left: 430) {
            Card("Battery") {
                HStack {
                    ForEach(ProtocolSpec.batteries, id: \.name) { b in
                        Button(b.name == "intraop_et" ? "Essential tremor" : "Parkinson disease") {
                            battery = b.name
                        }
                        .buttonStyle(Pad(kind: b.name == battery ? .primary : .plain))
                    }
                }
                Field("Tested arm") {
                    HStack {
                        ForEach(Side.allCases, id: \.self) { s in
                            Button(s.rawValue.capitalized) { side = s }
                                .buttonStyle(Pad(kind: side == s ? .primary : .plain))
                        }
                    }
                    .frame(maxWidth: 260)
                }
                Choice(
                    label: "Target", options: targets, title: { $0 },
                    value: Binding(get: { place }, set: { target = $0 }))
            }
            Card("Sensors and sites") { SiteList(template: "intraop") }
        } b: {
            if let dir = e.lastSession, e.intraop != nil { Finished(dir: dir) }
            Card("Session") {
                PatientFields(dbs: false)
                StartButton(
                    title: "Start intraoperative session", template: "intraop", side: side, intraop: true
                ) {
                    model.startIntraop(spec, side: side!, target: place)
                }
            }
            Card("Tasks") {
                ForEach(spec.tasks, id: \.name) { t in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(t.title).font(.body.weight(.semibold))
                            if t.name == spec.coreTask.name { Chip("dose-response task", Palette.accent) }
                            Spacer()
                            Text(clockText(t.duration_s)).monospacedDigit().foregroundStyle(Palette.muted)
                        }
                        Text(t.prompt).font(.subheadline).foregroundStyle(Palette.muted)
                    }
                }
                Text(
                    "Research use. The app does not read or control the stimulator and does not recommend a contact."
                )
                .font(.footnote).foregroundStyle(Palette.amber)
            }
        }
    }

    // MARK: during

    private func running(_ e: Engine, _ r: IntraopRunner) -> some View {
        Columns(left: 372) {
            trialCard(e, r)
            stimCard(r)
            effectCard(e, r)
            Button("Stop session") { confirmStop = true }.buttonStyle(Pad(kind: .danger))
                .confirmationDialog(
                    "Stop the session?", isPresented: $confirmStop, titleVisibility: .visible
                ) {
                    Button("Stop and save", role: .destructive) { model.stop() }
                }
        } b: {
            LiveBar()
            Traces(nodes: [e.mainNode].compactMap { $0 }, laneHeight: 110)
            DosePlot(doses: e.doses)
            trialList(e)
        }
        .sheet(item: $sheet) {
            switch $0 {
            case .settings:
                StimSheet(title: "Settings", stim: r.stim) { new in model.intraop { $0.setStim(new) } }
            case .trial(let n):
                if let t = e.trials.first(where: { $0.trial == n }) { TrialSheet(trial: t) }
            }
        }
    }

    private func trialCard(_ e: Engine, _ r: IntraopRunner) -> some View {
        Card(active: r.running) {
            if let t = r.current {
                Text(r.battery.tasks.first { t.name.hasSuffix($0.name) }?.title ?? t.title)
                    .font(.title2.weight(.bold))
                Text(t.prompt).font(.title3)
                TrialClock(duration: t.duration_s)
                Button("Stop trial") { model.intraop { $0.endTrial() } }.buttonStyle(Pad(kind: .warning))
            } else {
                let core = r.battery.coreTask
                Text("Start trial").font(.subheadline.weight(.semibold)).foregroundStyle(Palette.muted)
                Button("\(core.title), \(Int(core.duration_s)) s") {
                    model.intraop { $0.beginTrial(core.name) }
                }
                .buttonStyle(Pad(kind: .primary)).accessibilityIdentifier("core-trial")
                LazyVGrid(columns: [GridItem(), GridItem()], spacing: 8) {
                    ForEach(r.battery.tasks.filter { $0.name != core.name }, id: \.name) { t in
                        Button("\(t.title), \(Int(t.duration_s)) s") {
                            model.intraop { $0.beginTrial(t.name) }
                        }
                        .buttonStyle(Pad())
                    }
                }
                if let last = e.trials.last {
                    Button(last.accepted ? "Reject \(last.tag)" : "Restore \(last.tag)") {
                        model.intraop { $0.setLastTrial(rejected: last.accepted) }
                    }
                    .buttonStyle(Pad())
                }
            }
        }
    }

    private func stimCard(_ r: IntraopRunner) -> some View {
        let step = r.settings.amplitude_step
        func change(_ by: Double) {
            model.intraop {
                var s = $0.stim
                s.amplitude = max(0, s.amplitude + by)
                $0.setStim(s)
            }
        }
        return Card("Logged settings") {
            Group {
                Field("Stage") {
                    Picker(
                        "Stage",
                        selection: Binding(get: { r.stage }, set: { s in model.intraop { $0.setStage(s) } })
                    ) {
                        ForEach(Stage.allCases, id: \.self) { Text($0.title).tag($0) }
                    }
                    .fixedSize()
                    .accessibilityIdentifier("stage")
                }
                HStack(spacing: 10) {
                    Button("- \(number(step))") { change(-step) }.buttonStyle(Pad())
                        .disabled(!r.stim.on).frame(width: 92)
                        .accessibilityLabel("Amplitude down")
                    VStack(spacing: 0) {
                        Text(r.stim.amplitudeText).font(.system(size: 34, weight: .bold).monospacedDigit())
                            .foregroundStyle(r.stim.on ? Palette.amber : Palette.text)
                            .accessibilityIdentifier("amplitude")
                        Text("stimulation").font(.footnote).foregroundStyle(Palette.muted)
                    }
                    .frame(maxWidth: .infinity)
                    Button("+ \(number(step))") { change(step) }.buttonStyle(Pad())
                        .disabled(r.stage == .preInsertion || r.stim.amplitude >= maxAmplitude)
                        .frame(width: 92)
                        .accessibilityLabel("Amplitude up")
                }
                Button {
                    sheet = .settings
                } label: {
                    VStack(spacing: 2) {
                        Text("\(r.stim.target), \(r.stim.place) mm, \(r.stim.contacts)")
                        Text("\(number(r.stim.pulse_width_us)) us, \(number(r.stim.frequency_hz)) Hz")
                            .font(.footnote).foregroundStyle(Palette.muted)
                    }
                }
                .buttonStyle(Pad()).accessibilityIdentifier("settings")
            }
            .disabled(r.running)
            if r.stim.on {
                Button("Stimulation is off: start washout") { model.intraop { $0.startWashout() } }
                    .buttonStyle(Pad(kind: .warning))
            } else {
                Washout()
            }
            Text("Set the stimulator first, then log the change here.")
                .font(.footnote).foregroundStyle(Palette.muted)
        }
    }

    private func effectCard(_ e: Engine, _ r: IntraopRunner) -> some View {
        Card("Side effect at \(r.stim.amplitudeText)") {
            LazyVGrid(columns: [GridItem(), GridItem()], spacing: 8) {
                Button("Paresthesia, transient") {
                    model.intraop { $0.addSideEffect("paresthesia", persistent: false) }
                }
                .buttonStyle(Pad())
                Button("Paresthesia, persistent") {
                    model.intraop { $0.addSideEffect("paresthesia", persistent: true) }
                }
                .buttonStyle(Pad())
                ForEach(sideEffects.filter { $0 != "paresthesia" }, id: \.self) { s in
                    Button(pretty(s)) { model.intraop { $0.addSideEffect(s, persistent: true) } }
                        .buttonStyle(Pad())
                }
            }
            if let last = e.effects.last {
                HStack {
                    Text("\(pretty(last.effect)) at \(last.stim.amplitudeText)")
                    Spacer()
                    Button("Undo") { model.intraop { $0.undoSideEffect() } }
                        .buttonStyle(Pad(wide: false))
                }
            }
        }
    }

    private func trialList(_ e: Engine) -> some View {
        Card("Trials") {
            if e.trials.isEmpty { Text("None yet.").foregroundStyle(Palette.muted) }
            ForEach(e.trials.reversed()) { t in
                Button {
                    sheet = .trial(t.trial)
                } label: {
                    TrialRow(trial: t).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                Divider().overlay(Palette.border)
            }
        }
    }
}

private struct TrialClock: View {
    @Environment(AppModel.self) private var model
    var duration: Double
    var body: some View {
        let _ = model.frame
        let t = model.engine.runner?.taskElapsed ?? 0
        Text("\(Int(max(0, t))) / \(Int(duration)) s").font(
            .system(size: 40, weight: .bold).monospacedDigit())
        ProgressView(value: min(1, max(0, t / duration)))
    }
}

private struct Washout: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let _ = model.slow
        if let r = model.engine.intraop, let off = r.sinceOff {
            let left = r.washoutLeft
            Text(
                left > 0
                    ? "Washout \(clockText(left.rounded(.up))) left"
                    : "Washout complete, off for \(clockText(off))"
            )
            .font(.body.weight(.semibold).monospacedDigit())
            .foregroundStyle(left > 0 ? Palette.amber : Palette.green)
        }
    }
}

/// Tremor of the tested arm now, against the reference trial.
private struct LiveBar: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let _ = model.slow
        let e = model.engine
        Card("Tremor now, \(e.mainSite() ?? "")") {
            if let n = e.mainNode, let s = e.live(node: n), let r = e.intraop {
                let task =
                    r.battery.tasks.first { r.current?.name.hasSuffix($0.name) ?? false }
                    ?? r.battery.coreTask
                let ref = e.reference(task: task.name)
                let base = ref?.metrics?.gyroRmsDps
                let top = max(base ?? 0, s.rms) * 1.15 + 1
                HStack(alignment: .firstTextBaseline, spacing: 18) {
                    Text("\(fixed(s.rms)) deg/s").font(.system(size: 34, weight: .bold).monospacedDigit())
                        .lineLimit(1).minimumScaleFactor(0.6)
                    Text("\(fixed(s.peak.freq)) Hz").font(.title3.monospacedDigit())
                        .foregroundStyle(Palette.muted)
                    Spacer()
                    if let base, let ref {
                        VStack(alignment: .trailing) {
                            Text(String(format: "%+.0f%%", 100 * (s.rms / base - 1)))
                                .font(.title.weight(.bold).monospacedDigit())
                            Text(
                                "against \(ref.tag), \(ref.stage == .preInsertion ? "before insertion" : "stim off")"
                            )
                            .font(.footnote).foregroundStyle(Palette.muted)
                        }
                    }
                }
                GeometryReader { g in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Palette.panel2)
                        Capsule().fill(Palette.accent).frame(width: g.size.width * s.rms / top)
                        if let base {
                            Rectangle().fill(Palette.text).frame(width: 3)
                                .offset(x: g.size.width * base / top)
                        }
                    }
                }
                .frame(height: 22)
                Text(
                    base == nil
                        ? "No reference for \(task.title.lowercased()) at this track and depth: run it with stimulation off."
                        : "Last 5 s, \(number(C.tremorBand.0))-\(number(C.tremorBand.1)) Hz. White line: reference."
                )
                .font(.footnote).foregroundStyle(base == nil ? Palette.amber : Palette.muted)
            } else {
                Text("No data from this sensor.").foregroundStyle(Palette.red).frame(minHeight: 60)
            }
        }
    }
}

/// Tremor reduction against amplitude, one line per contact configuration.
private struct DosePlot: View {
    var doses: [DoseResponse]
    private struct Point: Identifiable {
        var id: String
        var name: String
        var x: Double
        var y: Double
    }

    var body: some View {
        Card("Tremor reduction against amplitude") {
            let shown = Array(doses.suffix(4))
            if shown.isEmpty {
                Text("Appears after the first trial with stimulation on.").foregroundStyle(Palette.muted)
            } else {
                let points = shown.flatMap { d in
                    d.curve.map {
                        Point(id: "\(d.id) \($0.amplitude)", name: name(d), x: $0.amplitude, y: $0.reduction)
                    }
                }
                Chart {
                    ForEach(C.intraopReductionCuts, id: \.self) { cut in
                        RuleMark(y: .value("Reduction", cut)).foregroundStyle(Palette.muted)
                            .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 4]))
                    }
                    ForEach(points) { p in
                        LineMark(x: .value("Amplitude", p.x), y: .value("Reduction", p.y))
                            .foregroundStyle(by: .value("Contacts", p.name))
                        PointMark(x: .value("Amplitude", p.x), y: .value("Reduction", p.y))
                            .foregroundStyle(by: .value("Contacts", p.name)).symbolSize(70)
                    }
                    ForEach(shown.filter { $0.sideEffectThreshold.isFinite }) { d in
                        RuleMark(x: .value("Amplitude", d.sideEffectThreshold))
                            .foregroundStyle(Palette.red)
                            .annotation(position: .top, alignment: .trailing) {
                                Text(shown.count > 1 ? "side effect, \(d.stim.contacts)" : "side effect")
                                    .font(.caption).foregroundStyle(Palette.red)
                            }
                    }
                }
                .chartForegroundStyleScale(
                    domain: shown.map(name), range: Array(Palette.channels.prefix(shown.count))
                )
                .chartXScale(domain: 0...max(4, (shown.map(\.maxTested).max() ?? 0) + 0.5))
                .chartYScale(domain: min(0, points.map(\.y).min() ?? 0)...100)
                .chartXAxisLabel("Amplitude, \(shown[0].stim.unit)")
                .chartYAxisLabel("Reduction, %")
                .frame(height: 230)
                ForEach(shown) { d in
                    Text(summary(d)).font(.subheadline).foregroundStyle(Palette.muted)
                }
            }
        }
    }

    private func name(_ d: DoseResponse) -> String { "\(d.stim.place) mm, \(d.stim.contacts), \(d.pulse)" }

    private func summary(_ d: DoseResponse) -> String {
        let cuts = d.thresholds.map {
            "\(Int($0.cut))% "
                + ($0.amplitude.isFinite
                    ? "from \(number($0.amplitude)) \(d.stim.unit)\($0.held ? "" : " (not held)")"
                    : "not reached")
        }
        let se =
            d.sideEffectThreshold.isFinite
            ? "side effect from \(number(d.sideEffectThreshold)) \(d.stim.unit)"
            : "no limiting side effect up to \(number(d.maxTested)) \(d.stim.unit)"
        return "\(d.stim.contacts): " + (cuts + [se]).joined(separator: "; ")
    }
}

private struct TrialRow: View {
    var trial: Trial
    var body: some View {
        let t = trial
        let m = t.metrics
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(t.tag)  \(pretty(t.task))").font(.body.weight(.semibold))
                    .strikethrough(!t.accepted)
                Text("\(t.stim.label)\(t.corrected ? ", corrected" : "")")
                    .font(.footnote).foregroundStyle(Palette.muted)
                if !t.flags.isEmpty {
                    Text(t.flags.joined(separator: ", ")).font(.footnote).foregroundStyle(Palette.amber)
                }
                if let s = t.score {
                    Text("\(s.scale) \(s.item): \(number(s.value))").font(.footnote)
                        .foregroundStyle(Palette.muted)
                }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 2) {
                if t.reductionPct.isFinite {
                    Text("\(fixed(t.reductionPct, 0))% less").font(.body.weight(.bold))
                } else {
                    Text(t.status).font(.subheadline)
                        .foregroundStyle(t.accepted ? Palette.muted : Palette.red)
                }
                if let m, m.gyroRmsDps.isFinite {
                    Text(
                        "\(fixed(m.gyroRmsDps)) deg/s"
                            + (m.present ? ", \(fixed(m.peakHz)) Hz" : ", no tremor")
                    )
                    .font(.footnote)
                } else if let tap = m?.tapping {
                    Text("\(fixed(tap.freqHz)) Hz, \(fixed(tap.amplitudeDeg, 0)) deg").font(.footnote)
                }
            }
            .monospacedDigit()
        }
        .frame(minHeight: 48)
    }
}

// MARK: sheets

/// Values of `Stim` as form fields.
private struct StimFields: View {
    @Binding var stim: Stim
    var amplitude: Bool

    var body: some View {
        Picker("Track", selection: $stim.track) {
            ForEach(tracks, id: \.self) { Text(pretty($0)).tag($0) }
        }
        Stepper(
            "Depth \(String(format: "%+.1f", stim.depth_mm)) mm (positive: above target)",
            value: $stim.depth_mm, in: -30...30, step: 0.5)
        LabeledContent("Cathode (-)") { contact("0, or 2a 2b", $stim.cathode) }
        LabeledContent("Anode (+)") { contact("case", $stim.anode) }
        if amplitude {
            Stepper(
                "Amplitude \(number(stim.amplitude)) \(stim.unit)", value: $stim.amplitude,
                in: 0.1...maxAmplitude, step: 0.1)
        }
        Stepper(
            "Pulse width \(number(stim.pulse_width_us)) us", value: $stim.pulse_width_us, in: 10...450,
            step: 10)
        Stepper("Frequency \(number(stim.frequency_hz)) Hz", value: $stim.frequency_hz, in: 2...250, step: 5)
    }

    private func contact(_ example: String, _ text: Binding<String>) -> some View {
        TextField(example, text: text).multilineTextAlignment(.trailing)
            .textInputAutocapitalization(.never).autocorrectionDisabled()
    }
}

extension Stim {
    /// As typed, without stray spaces and rounding errors. Nil without both contacts.
    fileprivate var tidy: Stim? {
        var s = self
        s.cathode = cathode.trimmingCharacters(in: .whitespaces)
        s.anode = anode.trimmingCharacters(in: .whitespaces)
        s.amplitude = (amplitude * 100).rounded() / 100
        return s.cathode.isEmpty || s.anode.isEmpty ? nil : s
    }
}

private struct StimSheet: View {
    @Environment(\.dismiss) private var dismiss
    var title: String
    @State var stim: Stim
    var save: (Stim) -> Void
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    StimFields(stim: $stim, amplitude: false)
                } footer: {
                    Text("After a change of track, depth or contacts the logged amplitude goes back to off.")
                }
            }
            .navigationTitle(title).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        if let s = stim.tidy { save(s) }
                        dismiss()
                    }
                    .disabled(stim.tidy == nil)
                }
            }
        }
    }
}

/// Clinician score, and settings that were logged wrong.
private struct TrialSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    var trial: Trial
    @State private var stim: Stim
    @State private var scale: String
    @State private var item: String
    @State private var value: Double?

    init(trial: Trial) {
        self.trial = trial
        _stim = State(initialValue: trial.stim)
        _scale = State(initialValue: trial.score?.scale ?? scoreScales[0])
        _item = State(initialValue: trial.score?.item ?? "")
        _value = State(initialValue: trial.score?.value)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Clinician score") {
                    Picker("Scale", selection: $scale) {
                        ForEach(scoreScales, id: \.self) { Text($0).tag($0) }
                    }
                    TextField("Item, for example 3.17", text: $item)
                    Picker("Score", selection: $value) {
                        Text("none").tag(Double?.none)
                        ForEach(Array(stride(from: 0.0, through: 4, by: 0.5)), id: \.self) {
                            Text(number($0)).tag(Double?.some($0))
                        }
                    }
                }
                Section("Correct the settings of this trial") {
                    StimFields(stim: $stim, amplitude: trial.stim.on)
                }
            }
            .navigationTitle("\(trial.tag)  \(pretty(trial.task))").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save() }.disabled(stim.tidy == nil)
                }
            }
        }
    }

    private func save() {
        guard let new = stim.tidy else { return }
        let score = value.map { Score(scale: scale, item: item, value: $0) }
        model.intraop {
            $0.updateTrial(trial.trial, score: score, stim: new == trial.stim ? nil : new)
        }
        dismiss()
    }
}
