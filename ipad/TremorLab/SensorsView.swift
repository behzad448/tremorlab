import SwiftUI
import TremorCore

struct SensorsView: View {
    @Environment(AppModel.self) private var model
    @State private var showAll = false

    var body: some View {
        Columns(left: 370) {
            bluetooth
            simulator
        } b: {
            Traces(nodes: model.nodes)
            SpectrumView(nodes: model.nodes)
        }
        .onDisappear { model.stopScan() }
    }

    private var bluetooth: some View {
        Card("Bluetooth sensors (WT9011DCL-BT50)") {
            let b = model.bluetooth
            if let p = b.problem { Text(p).foregroundStyle(Palette.amber) }
            ForEach(b.devices) { d in
                DeviceRow(device: d)
                Divider().overlay(Palette.border)
            }
            if b.scanning && b.devices.isEmpty && b.problem == nil {
                HStack {
                    ProgressView()
                    Text("Searching. Switch the sensors on.").foregroundStyle(Palette.muted)
                }
            }
            Button(b.scanning ? "Stop searching" : "Search for sensors") {
                b.scanning ? model.stopScan() : model.scan(showAll: showAll)
            }
            .buttonStyle(Pad(kind: b.scanning ? .plain : .primary))
            Toggle("Show devices of other makers", isOn: $showAll)
                .frame(minHeight: 44)
                .onChange(of: showAll) { if b.scanning { model.scan(showAll: $1) } }
            Button("Number the sensors again") { model.renumber() }
                .buttonStyle(Pad()).disabled(model.engine.active)
            Text(
                "Every sensor keeps its number on this iPad. Label the housing. "
                    + "Numbering again frees the numbers of sensors that are not connected."
            )
            .font(.footnote).foregroundStyle(Palette.muted)
        }
    }

    private var simulator: some View {
        Card("Simulator") {
            Text("Sensors that do not exist, for trying the app. Reports carry the label Simulated.")
                .font(.footnote).foregroundStyle(Palette.muted)
            ForEach(Simulator.Scenario.allCases, id: \.self) { s in
                Button(s.title) { model.simulate(s) }
                    .buttonStyle(Pad(kind: model.scenario == s ? .primary : .plain))
            }
            if model.scenario != nil {
                Button("End simulation") { model.endSimulation() }.buttonStyle(Pad(kind: .warning))
            }
        }
        .disabled(model.engine.active)
    }
}

private struct DeviceRow: View {
    @Environment(AppModel.self) private var model
    var device: Device

    var body: some View {
        let n = model.numbers[device.id.uuidString]
        HStack(spacing: 12) {
            Text(n.map(String.init) ?? "-").font(.title2.weight(.bold)).frame(width: 30)
                .foregroundStyle(n.map(Palette.channel) ?? Palette.muted)
            VStack(alignment: .leading, spacing: 2) {
                Text(device.name).font(.body.weight(.semibold)).lineLimit(1)
                switch device.state {
                case .found: detail("Signal \(device.rssi) dBm")
                case .connecting: detail("Connecting", Palette.amber)
                case .failed(let why): detail(why, Palette.red)
                case .connected: if let n { SensorDetail(node: n) }
                }
            }
            Spacer()
            let on = device.state == .connected || device.state == .connecting
            Button(on ? "Release" : "Connect") {
                on ? model.disconnect(device) : model.connect(device)
            }
            .buttonStyle(Pad(kind: on ? .plain : .primary, wide: false))
            .disabled(model.engine.active)
        }
        .frame(minHeight: 52)
    }

    private func detail(_ s: String, _ c: Color = Palette.muted) -> some View {
        Text(s).font(.footnote).foregroundStyle(c)
    }
}

/// Rate, losses and battery of one sensor.
struct SensorDetail: View {
    @Environment(AppModel.self) private var model
    var node: Int
    var body: some View {
        let _ = model.slow
        let e = model.engine
        let s = e.sensors[node]
        let rate = s?.rate(now: e.now) ?? 0
        let parts = [
            rate > 0 ? "\(Int(rate.rounded())) Hz" : "no data",
            s.map { $0.gaps == 1 ? "1 gap" : "\($0.gaps) gaps" }, s?.batteryPct.map { "battery \($0)%" },
        ]
        Text(parts.compactMap { $0 }.joined(separator: ", "))
            .font(.footnote.monospacedDigit())
            .foregroundStyle(rate == 0 ? Palette.red : rate < 90 ? Palette.amber : Palette.muted)
    }
}

/// Which sensor sits where. The bar moves with the sensor, to tell them apart.
struct SiteList: View {
    @Environment(AppModel.self) private var model
    var template: String

    var body: some View {
        if model.nodes.isEmpty {
            Text("No sensor connected.").foregroundStyle(Palette.muted)
            Button("Go to Sensors") { model.tab = .sensors }.buttonStyle(Pad())
        }
        ForEach(model.nodes, id: \.self) { n in
            HStack(spacing: 10) {
                Text("\(n)").font(.title3.weight(.bold)).foregroundStyle(Palette.channel(n))
                    .frame(width: 26)
                MotionBar(node: n)
                SensorDetail(node: n).lineLimit(1)
                Spacer()
                Picker(
                    "Site of sensor \(n)",
                    selection: Binding(
                        get: { model.site(n, template) }, set: { model.setSite(n, template, $0) })
                ) {
                    ForEach(siteChoices, id: \.self) { Text($0).tag($0) }
                }
                .disabled(model.scenario != nil)
            }
            .frame(minHeight: 44)
        }
    }
}

private struct MotionBar: View {
    @Environment(AppModel.self) private var model
    var node: Int
    var body: some View {
        let _ = model.frame
        let e = model.engine
        let s = e.sensors[node]?.last(0.3, now: e.now) ?? []
        let v = s.map { x in (3..<6).map { pow(x.value($0), 2) }.reduce(0, +).squareRoot() }.max() ?? 0
        Capsule().fill(Palette.panel2).frame(width: 44, height: 8)
            .overlay(alignment: .leading) {
                Capsule().fill(Palette.channel(node)).frame(width: 44 * min(1, v / 200))
            }
            .accessibilityHidden(true)
    }
}
