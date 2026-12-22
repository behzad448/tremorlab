import SwiftUI
import TremorCore

@main
struct TremorLabApp: App {
    @State private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .preferredColorScheme(.dark)
                .tint(Palette.accent)
                .onAppear {
                    // for the UI test: -scenario intraop_pd -patient DEMO
                    let d = UserDefaults.standard
                    if let s = d.string(forKey: "scenario").flatMap(Simulator.Scenario.init) {
                        model.simulate(s)
                    }
                    if let p = d.string(forKey: "patient") { model.patient = p }
                }
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider().overlay(Palette.border)
            switch model.tab {
            case .sensors: SensorsView()
            case .record: RecordView()
            case .intraop: IntraopView()
            case .sessions: SessionsView()
            }
        }
        .background(Palette.bg.ignoresSafeArea())
        .foregroundStyle(Palette.text)
        .alert(
            "TremorLab",
            isPresented: Binding(get: { model.message != nil }, set: { if !$0 { model.message = nil } })
        ) {
            Button("OK") {}
        } message: {
            Text(model.message ?? "")
        }
        .onChange(of: model.engine.active || !model.nodes.isEmpty, initial: true) {
            // the screen stays on while sensors are connected
            UIApplication.shared.isIdleTimerDisabled = $1
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            ForEach(AppTab.allCases, id: \.self) { t in
                Button {
                    model.tab = t
                } label: {
                    Text(t.rawValue).font(.body.weight(.semibold))
                        .foregroundStyle(model.tab == t ? Palette.accent : Palette.muted)
                        .padding(.horizontal, 12).frame(minHeight: 48)
                        .background(
                            model.tab == t ? Palette.panel2 : .clear, in: RoundedRectangle(cornerRadius: 10)
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(model.tab == t ? .isSelected : [])
            }
            Spacer(minLength: 4)
            if model.scenario != nil { Chip("Simulated", Palette.amber) }
            SensorChip()
            RecordingChip()
        }
        .padding(.horizontal, 16).padding(.vertical, 6)
    }
}

private struct SensorChip: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let _ = model.slow
        let nodes = model.nodes
        let e = model.engine
        let live = nodes.filter { (e.sensors[$0]?.rate(now: e.now) ?? 0) > 0 }.count
        if !nodes.isEmpty {
            Chip("\(live)/\(nodes.count) sensors", live == nodes.count ? Palette.green : Palette.red)
        }
    }
}

private struct RecordingChip: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let _ = model.slow
        if let r = model.engine.runner {
            Chip("REC \(clockText(r.elapsed))", Palette.red).monospacedDigit()
        }
    }
}

/// Two columns that scroll on their own.
struct Columns<A: View, B: View>: View {
    var left: CGFloat
    @ViewBuilder var a: A
    @ViewBuilder var b: B
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            ScrollView { VStack(spacing: 12) { a }.padding(.vertical, 12) }.frame(width: left)
            ScrollView { VStack(spacing: 12) { b }.padding(.vertical, 12) }
        }
        .scrollIndicators(.hidden)
        .scrollDismissesKeyboard(.interactively)
        .padding(.horizontal, 12)
    }
}
