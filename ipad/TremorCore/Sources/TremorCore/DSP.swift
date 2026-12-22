import Foundation

/// Numerics that the Python version takes from numpy and scipy. Each function follows the
/// scipy definition (same padding, windows and scaling); tests compare the numbers.

// MARK: - Statistics

func mean(_ x: [Double]) -> Double { x.isEmpty ? .nan : x.reduce(0, +) / Double(x.count) }

/// Population standard deviation (numpy default).
func std(_ x: [Double]) -> Double {
    let m = mean(x)
    return (x.reduce(0) { $0 + ($1 - m) * ($1 - m) } / Double(x.count)).squareRoot()
}

func median(_ x: [Double]) -> Double { percentile(x, 50) }

/// Linear interpolation between order statistics.
func percentile(_ x: [Double], _ q: Double) -> Double {
    guard !x.isEmpty else { return .nan }
    let s = x.sorted()
    let k = q / 100 * Double(s.count - 1)
    let i = Int(k)
    return i + 1 < s.count ? s[i] + (k - Double(i)) * (s[i + 1] - s[i]) : s[i]
}

func centred(_ x: [Double]) -> [Double] {
    let m = mean(x)
    return x.map { $0 - m }
}

/// Slope of the least-squares line of y against its index.
func slope(_ y: [Double]) -> Double {
    let mx = Double(y.count - 1) / 2, my = mean(y)
    var num = 0.0, den = 0.0
    for (i, v) in y.enumerated() {
        num += (Double(i) - mx) * (v - my)
        den += (Double(i) - mx) * (Double(i) - mx)
    }
    return num / den
}

func detrended(_ x: [Double]) -> [Double] {
    guard x.count > 1 else { return x.map { _ in 0 } }
    let b = slope(x), m = mean(x), mx = Double(x.count - 1) / 2
    return x.enumerated().map { $1 - m - b * (Double($0) - mx) }
}

// MARK: - Butterworth filters

struct Complex {
    var re = 0.0, im = 0.0
    static func + (a: Self, b: Self) -> Self { .init(re: a.re + b.re, im: a.im + b.im) }
    static func - (a: Self, b: Self) -> Self { .init(re: a.re - b.re, im: a.im - b.im) }
    static func * (a: Self, b: Self) -> Self {
        .init(re: a.re * b.re - a.im * b.im, im: a.re * b.im + a.im * b.re)
    }
    static func / (a: Self, b: Self) -> Self {
        let d = b.re * b.re + b.im * b.im
        return .init(re: (a.re * b.re + a.im * b.im) / d, im: (a.im * b.re - a.re * b.im) / d)
    }
    var conjugate: Self { .init(re: re, im: -im) }
    var abs: Double { hypot(re, im) }
    var squareRoot: Self {
        let r = abs
        let a = max(0, (r + re) / 2).squareRoot(), b = max(0, (r - re) / 2).squareRoot()
        return .init(re: a, im: im < 0 ? -b : b)
    }
}

struct Biquad {
    var b: (Double, Double, Double)
    var a: (Double, Double)  // a1, a2; a0 = 1

    func response(_ z: Complex) -> Complex {
        let one = Complex(re: 1), zi = one / z, zi2 = zi * zi
        func c(_ v: Double) -> Complex { Complex(re: v) }
        return (c(b.0) + c(b.1) * zi + c(b.2) * zi2) / (one + c(a.0) * zi + c(a.1) * zi2)
    }
}

enum Band {
    case low(Double), high(Double), pass(Double, Double)
}

/// Butterworth sections; the order must be even.
func butter(_ band: Band, _ fs: Double = C.fs, order: Int = C.filterOrder) -> [Biquad] {
    precondition(order > 0 && order % 2 == 0)
    func warp(_ f: Double) -> Double { 2 * fs * tan(.pi * f / fs) }
    var poles: [Complex] = []
    let zeros: (Double, Double, Double)
    let unity: Complex  // point on the unit circle where the gain is one
    // prototype poles of the upper half plane; each stands for a conjugate pair
    let proto = (0..<order / 2).map { k -> Complex in
        let th = Double.pi * Double(2 * k + order + 1) / Double(2 * order)
        return Complex(re: cos(th), im: sin(th))
    }
    switch band {
    case .low(let f):
        poles = proto.map { $0 * Complex(re: warp(f)) }
        zeros = (1, 2, 1)
        unity = Complex(re: 1)
    case .high(let f):
        poles = proto.map { Complex(re: warp(f)) / $0 }
        zeros = (1, -2, 1)
        unity = Complex(re: -1)
    case .pass(let lo, let hi):
        let w1 = warp(lo), w2 = warp(hi), w0sq = w1 * w2
        for p in proto {
            let h = p * Complex(re: (w2 - w1) / 2)
            let r = (h * h - Complex(re: w0sq)).squareRoot
            poles += [h + r, h - r]
        }
        zeros = (1, 0, -1)
        let th = 2 * atan(w0sq.squareRoot() / (2 * fs))
        unity = Complex(re: cos(th), im: sin(th))
    }
    return poles.map { p in
        let k = Complex(re: 2 * fs)
        let z = (k + p) / (k - p)
        var s = Biquad(b: zeros, a: (-2 * z.re, z.re * z.re + z.im * z.im))
        let g = 1 / s.response(unity).abs
        s.b = (s.b.0 * g, s.b.1 * g, s.b.2 * g)
        return s
    }
}

/// Forward filter starting in the steady state for a constant input `x0`.
private func sosfilt(_ sos: [Biquad], _ x: [Double], steady x0: Double) -> [Double] {
    var y = x
    var level = x0
    for s in sos {
        let dc = (s.b.0 + s.b.1 + s.b.2) / (1 + s.a.0 + s.a.1)
        let out = level * dc
        var z2 = s.b.2 * level - s.a.1 * out
        var z1 = s.b.1 * level - s.a.0 * out + z2
        for i in y.indices {
            let v = y[i], w = s.b.0 * v + z1
            z1 = s.b.1 * v - s.a.0 * w + z2
            z2 = s.b.2 * v - s.a.1 * w
            y[i] = w
        }
        level = out
    }
    return y
}

/// Zero-phase filtering with odd padding, as scipy.signal.sosfiltfilt.
func filtfilt(_ sos: [Biquad], _ x: [Double]) -> [Double] {
    let n = x.count
    guard n >= 4 else { return x }
    let pad = min(3 * (2 * sos.count + 1), n - 1)
    let head = (1...pad).reversed().map { 2 * x[0] - x[$0] }
    let tail = (1...pad).map { 2 * x[n - 1] - x[n - 1 - $0] }
    var y = head + x + tail
    y = sosfilt(sos, y, steady: y[0])
    y.reverse()
    y = sosfilt(sos, y, steady: y[0])
    y.reverse()
    return Array(y[pad..<(pad + n)])
}

// MARK: - Fourier transform

/// Any length: radix 2, or Bluestein's method on top of it.
func fft(_ x: [Complex], inverse: Bool = false) -> [Complex] {
    let n = x.count
    guard n > 1 else { return x }
    var y: [Complex]
    if n & (n - 1) == 0 {
        y = radix2(x, sign: inverse ? 1 : -1)
    } else {
        let s = inverse ? 1.0 : -1.0
        let w = (0..<n).map { k -> Complex in
            let th = s * Double.pi * Double((k * k) % (2 * n)) / Double(n)
            return Complex(re: cos(th), im: sin(th))
        }
        var m = 1
        while m < 2 * n - 1 { m <<= 1 }
        var a = [Complex](repeating: Complex(), count: m), b = a
        for k in 0..<n {
            a[k] = x[k] * w[k]
            b[k] = w[k].conjugate
            if k > 0 { b[m - k] = w[k].conjugate }
        }
        let fa = radix2(a, sign: -1), fb = radix2(b, sign: -1)
        let c = radix2(zip(fa, fb).map { $0 * $1 }, sign: 1)
        y = (0..<n).map { Complex(re: c[$0].re / Double(m), im: c[$0].im / Double(m)) * w[$0] }
    }
    return inverse ? y.map { Complex(re: $0.re / Double(n), im: $0.im / Double(n)) } : y
}

private func radix2(_ x: [Complex], sign: Double) -> [Complex] {
    let n = x.count
    var y = x
    var j = 0
    for i in 1..<max(n, 1) {
        var bit = n >> 1
        while j & bit != 0 {
            j ^= bit
            bit >>= 1
        }
        j |= bit
        if i < j { y.swapAt(i, j) }
    }
    let tw = (0..<max(n / 2, 1)).map { k -> Complex in
        let th = sign * 2 * Double.pi * Double(k) / Double(n)
        return Complex(re: cos(th), im: sin(th))
    }
    var len = 2
    while len <= n {
        let half = len / 2, stride_ = n / len
        for s in stride(from: 0, to: n, by: len) {
            for k in 0..<half {
                let a = y[s + k], b = y[s + k + half] * tw[k * stride_]
                y[s + k] = a + b
                y[s + k + half] = a - b
            }
        }
        len <<= 1
    }
    return y
}

/// Phase of the analytic signal, unwrapped.
func hilbertPhase(_ x: [Double]) -> [Double] {
    let n = x.count
    var f = fft(x.map { Complex(re: $0) })
    for k in 0..<n {
        let keep = k == 0 || (n % 2 == 0 && k == n / 2)
        let g = keep ? 1.0 : (k < (n + 1) / 2 ? 2.0 : 0.0)
        f[k] = Complex(re: f[k].re * g, im: f[k].im * g)
    }
    var ph = fft(f, inverse: true).map { atan2($0.im, $0.re) }
    var turn = 0.0
    var last = ph.first ?? 0
    for i in ph.indices.dropFirst() {
        let raw = ph[i], d = raw - last
        if d > .pi { turn -= 2 * .pi } else if d < -.pi { turn += 2 * .pi }
        last = raw
        ph[i] = raw + turn
    }
    return ph
}

// MARK: - Peaks

/// Local maxima (middle of a plateau), as scipy.signal.find_peaks with distance and prominence.
func findPeaks(_ x: [Double], distance: Int, prominence: Double) -> [Int] {
    var peaks: [Int] = []
    var i = 1
    while i < x.count - 1 {
        if x[i - 1] < x[i] {
            var j = i
            while j + 1 < x.count && x[j + 1] == x[i] { j += 1 }
            if j + 1 < x.count && x[j + 1] < x[i] { peaks.append((i + j) / 2) }
            i = j + 1
        } else {
            i += 1
        }
    }
    // highest first; a peak closer than `distance` to a higher one goes
    var keep = [Bool](repeating: true, count: peaks.count)
    let order = peaks.indices.sorted { (x[peaks[$0]], $0) < (x[peaks[$1]], $1) }
    for k in order.reversed() where keep[k] {
        var m = k - 1
        while m >= 0 && peaks[k] - peaks[m] < distance {
            keep[m] = false
            m -= 1
        }
        m = k + 1
        while m < peaks.count && peaks[m] - peaks[k] < distance {
            keep[m] = false
            m += 1
        }
    }
    return zip(peaks, keep).filter { $1 }.map { $0.0 }.filter { p in
        var lo = x[p], hi = x[p]
        var k = p - 1
        while k >= 0 && x[k] <= x[p] {
            lo = min(lo, x[k])
            k -= 1
        }
        k = p + 1
        while k < x.count && x[k] <= x[p] {
            hi = min(hi, x[k])
            k += 1
        }
        return x[p] - max(lo, hi) >= prominence
    }
}

/// Projection of three columns on their first principal direction. The sign is arbitrary.
func principalAxis(_ x: Axes) -> [Double] {
    let c = x.map(centred)
    var m = (0..<3).map { i in (0..<3).map { j in zip(c[i], c[j]).reduce(0) { $0 + $1.0 * $1.1 } } }
    var v: [[Double]] = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    for _ in 0..<30 {  // Jacobi rotations
        for (p, q) in [(0, 1), (0, 2), (1, 2)] where Swift.abs(m[p][q]) > 1e-300 {
            let th = 0.5 * atan2(2 * m[p][q], m[q][q] - m[p][p])
            let co = cos(th), si = sin(th)
            for k in 0..<3 {
                (m[k][p], m[k][q]) = (co * m[k][p] - si * m[k][q], si * m[k][p] + co * m[k][q])
            }
            for k in 0..<3 {
                (m[p][k], m[q][k]) = (co * m[p][k] - si * m[q][k], si * m[p][k] + co * m[q][k])
                (v[k][p], v[k][q]) = (co * v[k][p] - si * v[k][q], si * v[k][p] + co * v[k][q])
            }
        }
    }
    let k = (0..<3).max { m[$0][$0] < m[$1][$1] }!
    return c[0].indices.map { i in c[0][i] * v[0][k] + c[1][i] * v[1][k] + c[2][i] * v[2][k] }
}
