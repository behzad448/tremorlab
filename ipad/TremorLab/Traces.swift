import SwiftUI
import TremorCore

/// The last seconds of every sensor, one lane each, x, y and z in one colour.
struct Traces: View {
    @Environment(AppModel.self) private var model
    var nodes: [Int]
    var template: String?
    var laneHeight: CGFloat = 76
    private let seconds = 6.0

    var body: some View {
        Card {
            HStack {
                Text("Signal, last \(Int(seconds)) s").font(.subheadline.weight(.semibold))
                    .foregroundStyle(Palette.muted)
                Spacer()
                @Bindable var m = model
                Picker("Signal", selection: $m.showGyro) {
                    Text("Rotation").tag(true)
                    Text("Acceleration").tag(false)
                }
                .pickerStyle(.segmented).frame(width: 240)
            }
            if nodes.isEmpty {
                Text("No sensor connected.").foregroundStyle(Palette.muted)
                    .frame(maxWidth: .infinity, minHeight: 120)
            } else {
                canvas.frame(height: laneHeight * CGFloat(nodes.count))
                    .accessibilityLabel("Live signal of \(nodes.count) sensors")
            }
        }
    }

    private var canvas: some View {
        Canvas { ctx, size in
            _ = model.frame
            let e = model.engine
            let now = e.now
            let first = model.showGyro ? 3 : 0
            let lanes = nodes.map { n in
                points(e.sensors[n].map { Array($0.last(seconds, now: now)) } ?? [], now, first)
            }
            let peak = lanes.joined().joined().map { abs($0.y) }.max() ?? 0
            let steps =
                model.showGyro
                ? [5.0, 10, 25, 50, 100, 250, 500, 1000, 2000, 4000]
                : [0.02, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 32]
            let scale = steps.first { $0 >= peak } ?? steps.last!
            for (i, axes) in lanes.enumerated() {
                let n = nodes[i]
                let mid = laneHeight * (CGFloat(i) + 0.5)
                var zero = Path()
                zero.move(to: CGPoint(x: 0, y: mid))
                zero.addLine(to: CGPoint(x: size.width, y: mid))
                ctx.stroke(zero, with: .color(Palette.border), lineWidth: 1)
                for (k, axis) in axes.enumerated() {
                    var path = Path()
                    path.addLines(
                        axis.map {
                            CGPoint(
                                x: size.width * (1 + $0.x / seconds),
                                y: mid - $0.y / scale * (laneHeight / 2 - 4))
                        })
                    ctx.stroke(
                        path, with: .color(Palette.channel(n).opacity([1, 0.65, 0.4][k])), lineWidth: 1.5)
                }
                let site = e.sites[n] ?? template.map { model.site(n, $0) }
                ctx.draw(
                    Text("\(n)  \(site ?? "")").font(.footnote.weight(.semibold))
                        .foregroundColor(Palette.text),
                    at: CGPoint(x: 4, y: mid - laneHeight / 2 + 4), anchor: .topLeading)
            }
            ctx.draw(
                Text("±\(number(scale)) \(model.showGyro ? "deg/s" : "g")").font(.footnote)
                    .foregroundColor(Palette.muted),
                at: CGPoint(x: size.width - 4, y: 4), anchor: .topTrailing)
        }
    }

    /// Time before now and value without the mean. Samples of one radio burst share an arrival
    /// time; they are drawn one sample period apart.
    private func points(_ s: [Sample], _ now: Int64, _ first: Int) -> [[CGPoint]] {
        guard !s.isEmpty else { return [[], [], []] }
        var x = [Double](repeating: 0, count: s.count)
        var behind = 0.0
        for i in s.indices.reversed() {
            behind = i + 1 < s.count && s[i + 1].ns == s[i].ns ? behind + 1 : 0
            x[i] = Double(s[i].ns - now) / 1e9 - behind / C.fs
        }
        return (first..<first + 3).map { k in
            let v = s.map { $0.value(k) }
            let m = v.reduce(0, +) / Double(v.count)
            return zip(x, v).map { CGPoint(x: $0, y: $1 - m) }
        }
    }
}

/// Spectrum of one sensor over the last 5 s.
struct SpectrumView: View {
    @Environment(AppModel.self) private var model
    var nodes: [Int]
    var template: String?

    var body: some View {
        Card("Spectrum, last 5 s") {
            let node = nodes.contains(model.selected) ? model.selected : nodes.first
            if nodes.count > 1 {
                HStack(spacing: 8) {
                    ForEach(nodes, id: \.self) { n in
                        Button("\(n)") { model.selected = n }
                            .buttonStyle(Pad(kind: n == node ? .primary : .plain))
                            .accessibilityLabel("Sensor \(n)")
                    }
                }
            }
            if let node, let s = model.spectra[node] {
                HStack(spacing: 24) {
                    let site = model.engine.sites[node] ?? template.map { model.site(node, $0) }
                    if let site { value(site, "site") }
                    value("\(fixed(s.peak.freq)) Hz", "peak")
                    value(
                        model.showGyro ? "\(fixed(s.rms)) deg/s" : "\(fixed(s.rms, 3)) g",
                        "RMS, \(number(C.tremorBand.0))-\(number(C.tremorBand.1)) Hz")
                }
                plot(s, Palette.channel(node)).frame(height: 150)
            } else {
                Text(node == nil ? "No sensor connected." : "Waiting for 4 s of data.")
                    .foregroundStyle(Palette.muted).frame(maxWidth: .infinity, minHeight: 150)
            }
        }
    }

    private func value(_ v: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(v).font(.title3.weight(.semibold).monospacedDigit())
            Text(label).font(.footnote).foregroundStyle(Palette.muted)
        }
    }

    private func plot(_ s: LiveSpectrum, _ color: Color) -> some View {
        Canvas { ctx, size in
            let hi = 20.0
            let h = size.height - 18
            let keep = s.psd.f.indices.filter { s.psd.f[$0] <= hi && s.psd.f[$0] >= 0.5 }
            let top = max(keep.map { s.psd.p[$0] }.max() ?? 0, 1e-12)
            func at(_ i: Int) -> CGPoint {
                CGPoint(x: size.width * s.psd.f[i] / hi, y: h * (1 - s.psd.p[i] / top))
            }
            for f in stride(from: 0.0, through: hi, by: 5) {
                let x = size.width * f / hi
                var grid = Path()
                grid.move(to: CGPoint(x: x, y: 0))
                grid.addLine(to: CGPoint(x: x, y: h))
                ctx.stroke(grid, with: .color(Palette.border), lineWidth: 1)
                ctx.draw(
                    Text(f == hi ? "20 Hz" : number(f)).font(.caption).foregroundColor(Palette.muted),
                    at: CGPoint(x: x, y: size.height),
                    anchor: f == 0 ? .bottomLeading : f == hi ? .bottomTrailing : .bottom)
            }
            var line = Path()
            line.addLines(keep.map(at))
            ctx.stroke(line, with: .color(color), lineWidth: 2)
        }
        .accessibilityLabel("Spectrum, peak at \(fixed(s.peak.freq)) hertz")
    }
}
