import SwiftUI
import TremorCore

/// Timed protocols and free run.
struct RecordView: View {
    @Environment(AppModel.self) private var model
    @State private var name = "rest_only"
    @State private var confirmStop = false

    var body: some View {
        let e = model.engine
        if e.intraop != nil && e.active {
            Notice(
                text: "An intraoperative session is running.", button: "Go to Intraop DBS", tab: .intraop)
        } else if e.active {
            running(e)
        } else {
            setup(e)
        }
    }

    // MARK: before

    private func setup(_ e: Engine) -> some View {
        let spec = ProtocolSpec.named(name)!
        return Columns(left: 400) {
            Card("Protocol") {
                ForEach(ProtocolSpec.timed, id: \.name) { p in
                    Button {
                        name = p.name
                    } label: {
                        HStack {
                            Text(p.title)
                            Spacer()
                            Text(p.totalS > 0 ? clockText(p.totalS) : "open").monospacedDigit()
                        }
                    }
                    .buttonStyle(Pad(kind: p.name == name ? .primary : .plain))
                }
            }
            Card("Sensors and sites") { SiteList(template: spec.sensor_template) }
        } b: {
            if let dir = e.lastSession, e.intraop == nil { Finished(dir: dir) }
            Card("Session") {
                PatientFields()
                StartButton(title: "Start \(spec.title.lowercased())", template: spec.sensor_template) {
                    model.start(spec)
                }
            }
            Card("Tasks") {
                ForEach(spec.tasks, id: \.name) { t in
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(t.title).font(.body.weight(.semibold))
                            Text(t.prompt).font(.subheadline).foregroundStyle(Palette.muted)
                        }
                        Spacer()
                        Text(t.openEnded ? "open" : clockText(t.duration_s)).monospacedDigit()
                            .foregroundStyle(Palette.muted)
                    }
                }
            }
        }
    }

    // MARK: during

    private func running(_ e: Engine) -> some View {
        Columns(left: 400) {
            if let t = e.runner?.current {
                Card(active: true) {
                    Text(t.title).font(.title2.weight(.bold))
                    Text(t.prompt).font(.title3)
                    TaskClock(duration: t.duration_s)
                }
                Card {
                    Button("Marker") { model.act(ProtocolRunner.self) { $0.marker() } }
                        .buttonStyle(Pad(kind: .primary))
                    if !t.openEnded {
                        HStack {
                            Button("Repeat task") {
                                model.act(ProtocolRunner.self) { $0.rejectCurrent(repeating: true) }
                            }
                            .buttonStyle(Pad())
                            Button("Reject, go on") {
                                model.act(ProtocolRunner.self) { $0.rejectCurrent(repeating: false) }
                            }
                            .buttonStyle(Pad())
                        }
                        Button("End task early") { model.act(ProtocolRunner.self) { $0.skip() } }
                            .buttonStyle(Pad())
                        Text("Repeat and Reject mark the present run as rejected. Its data are kept.")
                            .font(.footnote).foregroundStyle(Palette.muted)
                    }
                }
            } else {
                Card(active: true) {
                    Text("All tasks done").font(.title2.weight(.bold))
                    Text("Check the runs, then finish the session.").foregroundStyle(Palette.muted)
                }
            }
            let done = e.runner?.done == true
            Button(done ? "Finish session" : "Stop session") {
                if done { model.stop() } else { confirmStop = true }
            }
            .buttonStyle(Pad(kind: done ? .primary : .danger))
            .confirmationDialog("Stop the session?", isPresented: $confirmStop, titleVisibility: .visible) {
                Button("Stop and save", role: .destructive) { model.stop() }
            }
            if !e.runs.isEmpty {
                Card("Runs") { ForEach(e.runs) { RunRow(run: $0) } }
            }
        } b: {
            let nodes = e.sites.keys.sorted()
            Traces(nodes: nodes, laneHeight: nodes.count > 4 ? 58 : 76)
            SpectrumView(nodes: nodes)
        }
    }
}

private struct TaskClock: View {
    @Environment(AppModel.self) private var model
    var duration: Double
    var body: some View {
        let _ = model.frame
        let t = model.engine.runner?.taskElapsed ?? 0
        if duration > 0 {
            Text(clockText((duration - t).rounded(.up))).font(
                .system(size: 54, weight: .bold).monospacedDigit())
            ProgressView(value: min(1, max(0, t / duration)))
        } else {
            Text(clockText(t)).font(.system(size: 54, weight: .bold).monospacedDigit())
        }
    }
}

private struct RunRow: View {
    @Environment(AppModel.self) private var model
    var run: Run

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("\(run.id)  \(run.task.title)").font(.body.weight(.semibold))
                    .strikethrough(run.rejected)
                Spacer()
                if run.t1 == nil {
                    Chip("running", Palette.accent)
                } else {
                    Button(run.rejected ? "Restore" : "Reject") {
                        model.setRun(run.id, rejected: !run.rejected)
                    }
                    .buttonStyle(Pad(wide: false))
                }
            }
            // sensors without a measure in this task only show up when data are missing
            ForEach(
                run.metrics.filter { $0.tremor != nil || $0.tapping != nil || $0.validPct < 95 }, id: \.node
            ) { m in
                HStack {
                    Text(m.site).frame(width: 80, alignment: .leading)
                    Text(summary(m)).monospacedDigit()
                }
                .font(.subheadline).foregroundStyle(Palette.muted)
            }
            Divider().overlay(Palette.border)
        }
    }

    private func summary(_ m: RunMetrics) -> String {
        if let t = m.tapping {
            return
                "\(fixed(t.count, 0)) taps, \(fixed(t.freqHz)) Hz, decrement \(fixed(t.decrementPct)) %/tap"
        }
        guard let t = m.tremor else { return "\(Int(m.validPct))% valid data" }
        return t.present
            ? "\(fixed(t.gyroPeak.freq)) Hz, \(fixed(t.gyroRmsDps)) deg/s"
            : "no tremor (\(fixed(t.gyroRmsDps)) deg/s)"
    }
}

// MARK: shared with the intraoperative screen

struct PatientFields: View {
    @Environment(AppModel.self) private var model
    var dbs = true
    var body: some View {
        @Bindable var m = model
        TextField("Pseudonym", text: $m.patient, prompt: Text("Pseudonym, for example P012"))
            .textFieldStyle(.roundedBorder).font(.title3)
            .textInputAutocapitalization(.characters).autocorrectionDisabled()
        Choice(label: "Medication", options: ["NA", "OFF", "ON"], title: { $0 }, value: $m.medication)
        if dbs {
            Choice(label: "DBS", options: ["NA", "off", "on"], title: { $0 }, value: $m.dbs)
            if model.dbs == "on" {
                TextField(
                    "DBS settings", text: $m.dbsSettings,
                    prompt: Text("Contacts, amplitude, pulse width, frequency")
                )
                .textFieldStyle(.roundedBorder)
            }
        }
        TextField("Notes", text: $m.notes, prompt: Text("Notes. No names, dates of birth or record numbers."))
            .textFieldStyle(.roundedBorder)
    }
}

struct StartButton: View {
    @Environment(AppModel.self) private var model
    var title: String
    var template: String
    var side: Side?
    var intraop = false
    var action: () -> Void
    var body: some View {
        let _ = model.slow
        let why = model.problem(template, side: side, intraop: intraop)
        if let why { Text(why).foregroundStyle(Palette.amber) }
        Button(title, action: action).buttonStyle(Pad(kind: .primary)).disabled(why != nil)
            .accessibilityIdentifier("start")
    }
}

struct Notice: View {
    @Environment(AppModel.self) private var model
    var text: String
    var button: String
    var tab: AppTab
    var body: some View {
        VStack(spacing: 16) {
            Text(text).font(.title3)
            Button(button) { model.tab = tab }.buttonStyle(Pad(kind: .primary, wide: false))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct Finished: View {
    var dir: URL
    var body: some View {
        if let s = try? StoredSession(dir: dir) {
            Card("Last session", active: true) { SessionRow(session: s) }
        }
    }
}
