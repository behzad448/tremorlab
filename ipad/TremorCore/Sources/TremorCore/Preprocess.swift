import Foundation

/// Three columns (x, y, z) of equal length.
public typealias Axes = [[Double]]

/// One sample of one sensor: raw counts as sent, and the time it arrived.
public struct Sample: Equatable, Sendable {
    public var node: Int
    public var ns: Int64
    /// ax ay az gx gy gz roll pitch yaw
    public var raw: [Int16]

    public init(node: Int, ns: Int64, raw: [Int16]) {
        self.node = node
        self.ns = ns
        self.raw = raw
    }

    public static let scale: [Double] =
        Array(repeating: 16.0 / 32768, count: 3) + Array(repeating: 2000.0 / 32768, count: 3)
        + Array(repeating: 180.0 / 32768, count: 3)

    public func value(_ k: Int) -> Double { Double(raw[k]) * Sample.scale[k] }
}

/// Samples per second from arrival times, ignoring gaps. Samples of one burst share a time, so
/// each arrival contributes (time since the previous one) / (samples in it).
func estimateRate(_ ns: [Int64], nominal: Double = C.fs) -> Double {
    var t: [Int64] = [], count: [Double] = []
    for v in ns.sorted() {
        if t.last == v { count[count.count - 1] += 1 } else {
            t.append(v)
            count.append(1)
        }
    }
    guard t.count >= 5 else { return nominal }
    let dt = zip(t.dropFirst(), t).map { Double($0 - $1) }
    let per = zip(dt, count.dropFirst()).map { $0 / $1 }
    let limit = C.gapFactor * median(per)
    var n = 0.0, span = 0.0
    for i in per.indices where per[i] < limit {
        n += count[i + 1]
        span += dt[i]
    }
    return n * 1e9 / span
}

/// Spread samples that arrived together back over the sample period; the last keeps its time.
func despreadBursts(_ ns: [Int64], rate: Double) -> [Int64] {
    guard ns.count > 1 else { return ns }
    let period = Int64(1e9 / rate)
    var out = ns
    var i = 0
    while i < ns.count {
        var j = i
        while j + 1 < ns.count && ns[j + 1] == ns[i] { j += 1 }
        for k in i...j { out[k] = ns[j] - Int64(j - k) * period }
        i = j + 1
    }
    for k in out.indices.dropFirst() { out[k] = max(out[k], out[k - 1]) }
    return out
}

/// One sensor over one stretch of time, on a uniform grid.
public struct SensorArrays {
    public var t: [Double]
    public var acc: Axes
    public var gyro: Axes
    public var angle: Axes
    public var gap: [Bool]
    public var nGaps: Int
    public var rateHz: Double

    /// `samples` in arrival order. `t0Ns` is the zero of `t`. Nil with fewer than 2 samples.
    public init?(_ samples: [Sample], t0Ns: Int64? = nil, fs: Double = C.fs) {
        guard samples.count >= 2 else { return nil }
        let ns = samples.map(\.ns)
        rateHz = estimateRate(ns, nominal: fs)
        let spread = despreadBursts(ns, rate: rateHz)
        let zero = Double(ns[0] - (t0Ns ?? ns[0])) / 1e9
        let ts = spread.map { Double($0 - spread[0]) / 1e9 + zero }
        let step = 1 / fs
        let n = max(0, Int(((ts[ts.count - 1] - ts[0]) / step).rounded(.up)))
        t = (0..<n).map { ts[0] + Double($0) * step }
        var cols = [[Double]](repeating: [Double](repeating: 0, count: n), count: 9)
        gap = [Bool](repeating: false, count: n)
        let limit = C.gapFactor / rateHz
        nGaps = zip(ts.dropFirst(), ts).filter { $0 - $1 > limit }.count
        var j = 0
        for i in 0..<n {
            while j + 2 < ts.count && ts[j + 1] <= t[i] { j += 1 }
            let d = ts[j + 1] - ts[j]
            let f = d > 0 ? (t[i] - ts[j]) / d : 1
            for k in 0..<9 {
                let a = samples[j].value(k), b = samples[j + 1].value(k)
                cols[k][i] = a + f * (b - a)
            }
            gap[i] = d > limit && t[i] > ts[j] && t[i] < ts[j + 1]
        }
        acc = Array(cols[0..<3])
        gyro = Array(cols[3..<6])
        angle = Array(cols[6..<9])
    }

    public var count: Int { t.count }

    public func slice(from t0: Double, to t1: Double) -> SensorArrays {
        let idx = t.indices.filter { t[$0] >= t0 && t[$0] <= t1 }
        var out = self
        guard let a = idx.first, let b = idx.last else {
            out.t = []
            out.gap = []
            out.acc = [[], [], []]
            out.gyro = out.acc
            out.angle = out.acc
            return out
        }
        func cut(_ x: Axes) -> Axes { x.map { Array($0[a...b]) } }
        out.t = Array(t[a...b])
        out.gap = Array(gap[a...b])
        out.acc = cut(acc)
        out.gyro = cut(gyro)
        out.angle = cut(angle)
        return out
    }

    /// True where data were measured: gaps and a short guard around them are left out.
    func valid(_ fs: Double = C.fs) -> [Bool] {
        let k = Int(C.gapGuardS * fs)
        var ok = [Bool](repeating: true, count: gap.count)
        for i in gap.indices where gap[i] {
            for m in max(0, i - k)...min(gap.count - 1, i + k) { ok[m] = false }
        }
        return ok
    }
}

/// High-pass 0.5 Hz, then 1-20 Hz, both zero phase.
func prepAcc(_ x: Axes, _ fs: Double = C.fs) -> Axes {
    let hp = butter(.high(C.accHpHz), fs)
    let bp = butter(.pass(C.bandLoHz, min(C.bandHiHz, fs / 2 - 1)), fs)
    return x.map { filtfilt(bp, filtfilt(hp, $0)) }
}

func prepGyro(_ x: Axes, _ fs: Double = C.fs) -> Axes {
    let bp = butter(.pass(C.bandLoHz, min(C.bandHiHz, fs / 2 - 1)), fs)
    return x.map { filtfilt(bp, detrended($0)) }
}
