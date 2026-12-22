import Foundation

public struct Spectrum: Sendable {
    public var f: [Double] = []
    public var p: [Double] = []
    public var isEmpty: Bool { f.isEmpty }
    func power(_ lo: Double, _ hi: Double) -> Double {
        zip(f, p).reduce(0) { $1.0 >= lo && $1.0 <= hi ? $0 + $1.1 : $0 }
    }
}

/// Welch spectrum summed over the axes: 2 s Hann segments, 50% overlap. With invalid samples,
/// only segments without any of them are used.
func welch(_ x: Axes, _ fs: Double = C.fs, valid: [Bool]? = nil) -> Spectrum {
    let len = x[0].count
    let n = min(Int(C.welchSegS * fs), len)
    guard n >= 8 else { return Spectrum() }
    let step = n - Int(Double(n) * C.welchOverlap)
    var starts = Array(stride(from: 0, through: len - n, by: step))
    if let valid {
        starts = starts.filter { s in valid[s..<(s + n)].allSatisfy { $0 } }
    }
    guard !starts.isEmpty else { return Spectrum() }
    let w = (0..<n).map { 0.5 - 0.5 * cos(2 * .pi * Double($0) / Double(n)) }
    let norm = 1 / (fs * w.reduce(0) { $0 + $1 * $1 } * Double(starts.count))
    let bins = n / 2 + 1
    var p = [Double](repeating: 0, count: bins)
    for col in x {
        for s in starts {
            let seg = centred(Array(col[s..<(s + n)]))
            let y = fft(zip(seg, w).map { Complex(re: $0 * $1) })
            for k in 0..<bins {
                let twice = k > 0 && !(n % 2 == 0 && k == n / 2)
                p[k] += (y[k].re * y[k].re + y[k].im * y[k].im) * norm * (twice ? 2 : 1)
            }
        }
    }
    return Spectrum(f: (0..<bins).map { Double($0) * fs / Double(n) }, p: p)
}

public struct Peak: Sendable {
    public var freq = Double.nan
    public var power = Double.nan
    public var halfWidth = Double.nan
    public var ratio = Double.nan
    public var snrDb = Double.nan
}

/// Strongest local maximum in the band, refined by a parabola. SNR is 0 dB without one: the
/// plain maximum can be the band edge, where slow movement slopes into the band.
func peak(_ s: Spectrum, _ band: (Double, Double) = C.tremorBand) -> Peak {
    let (f, p) = (s.f, s.p)
    let idx = f.indices.filter { f[$0] >= band.0 && f[$0] <= band.1 }
    guard !idx.isEmpty else { return Peak() }
    let tops = idx.filter { $0 > 0 && $0 < p.count - 1 && p[$0] >= p[$0 - 1] && p[$0] > p[$0 + 1] }
    var k = (tops.isEmpty ? idx : tops)[0]
    for i in tops.isEmpty ? idx : tops where p[i] > p[k] { k = i }
    let df = f[1] - f[0]
    var fk = f[k]
    if k > 0 && k < p.count - 1 {
        let a = log(p[k - 1] + 1e-30), b = log(p[k] + 1e-30), c = log(p[k + 1] + 1e-30)
        let den = a - 2 * b + c
        fk += (den != 0 ? min(0.5, max(-0.5, 0.5 * (a - c) / den)) : 0) * df
    }
    var lo = k, hi = k
    while lo > 0 && p[lo] > p[k] / 2 { lo -= 1 }
    while hi < p.count - 1 && p[hi] > p[k] / 2 { hi += 1 }
    let near = { (v: Double) in
        v >= fk - C.peakRatioHalfwidthHz && v <= fk + C.peakRatioHalfwidthHz
    }
    let rest = idx.filter { !near(f[$0]) }.map { p[$0] }
    let floor = rest.isEmpty ? 0 : median(rest)
    let total = s.power(C.bandLoHz, C.bandHiHz)
    return Peak(
        freq: fk, power: p[k], halfWidth: Double(hi - lo) * df,
        ratio: total > 0 ? f.indices.filter { near(f[$0]) }.reduce(0) { $0 + p[$1] } / total : .nan,
        snrDb: !tops.isEmpty && floor > 0 && p[k] > 0 ? 10 * log10(p[k] / floor) : 0)
}

/// RMS of the vector magnitude over the samples in `valid`.
func rmsMagnitude(_ y: Axes, valid: [Bool]) -> Double {
    var sum = 0.0, n = 0.0
    for i in valid.indices where valid[i] {
        for c in y { sum += c[i] * c[i] }
        n += 1
    }
    return (sum / n).squareRoot()
}

/// Band-passed RMS of the vector magnitude.
func bandRms(
    _ x: Axes, _ band: (Double, Double), _ fs: Double = C.fs, valid: [Bool]? = nil
) -> Double {
    let ok = valid ?? [Bool](repeating: true, count: x[0].count)
    guard x[0].count >= 30, ok.lazy.filter({ $0 }).count >= 30 else { return .nan }
    let sos = butter(.pass(band.0, band.1), fs)
    return rmsMagnitude(x.map { filtfilt(sos, $0) }, valid: ok)
}

func spectralEntropy(_ s: Spectrum) -> Double {
    let q = s.f.indices.filter { s.f[$0] >= C.bandLoHz && s.f[$0] <= C.bandHiHz }.map { s.p[$0] }
    let sum = q.reduce(0, +)
    guard sum > 0, q.count >= 2 else { return .nan }
    return -q.reduce(0) { $1 > 0 ? $0 + $1 / sum * log($1 / sum) : $0 } / log(Double(q.count))
}

/// SD of the instantaneous frequency around the peak (tremor stability index).
func instantaneousFreqSd(_ x: [Double], _ f0: Double, _ fs: Double = C.fs, valid: [Bool]) -> Double {
    guard f0.isFinite, Double(x.count) >= fs else { return .nan }
    let y = filtfilt(butter(.pass(max(0.5, f0 - 1.5), f0 + 1.5), fs), x)
    let ph = hilbertPhase(y)
    let inst = zip(ph.dropFirst(), ph).map { ($0 - $1) * fs / (2 * .pi) }
    let trim = Int(fs * 0.5)
    let edge = inst.count > 2 * trim + 2 ? trim : 0
    let keep = inst.indices.filter { valid[$0 + 1] && $0 >= edge && $0 < inst.count - edge }
    return keep.count > 2 ? std(keep.map { inst[$0] }) : .nan
}
