import Foundation

/// Enough movement in the band, and a real spectral peak rather than broadband motion.
func isTremor(rms: Double, snr: Double) -> Bool {
    rms >= C.tremorMinGyroRmsDps && snr >= C.tremorMinPeakSnrDb
}

public struct TremorMetrics {
    public var gyroPeak = Peak()
    public var gyroRmsDps = Double.nan
    public var accPeakHz = Double.nan
    public var accRmsG = Double.nan
    /// Peak-to-peak rotation of a sinusoid with this RMS velocity at the peak frequency.
    public var amplitudePpDeg = Double.nan
    public var stabilityIndexHz = Double.nan
    public var entropy = Double.nan
    public var dyskinesiaFraction = Double.nan
    public var present = false
    public var validPct = Double.nan
    /// Over 3 s windows
    public var tremorTimePct = Double.nan
    public var rmsP90Dps = Double.nan
    public var freqSdHz = Double.nan
    public var psdGyro = Spectrum()
    public var psdAcc = Spectrum()

    public init(_ arr: SensorArrays, fs: Double = C.fs) {
        let gyro = prepGyro(arr.gyro, fs), acc = prepAcc(arr.acc, fs)
        let ok = arr.valid(fs)
        psdGyro = welch(gyro, fs, valid: ok)
        psdAcc = welch(acc, fs, valid: ok)
        gyroPeak = peak(psdGyro)
        accPeakHz = peak(psdAcc).freq
        gyroRmsDps = bandRms(arr.gyro.map(centred), C.tremorBand, fs, valid: ok)
        accRmsG = bandRms(arr.acc.map(centred), C.tremorBand, fs, valid: ok)
        let pa = principalAxis(gyro)
        stabilityIndexHz = instantaneousFreqSd(pa, gyroPeak.freq, fs, valid: ok)
        entropy = spectralEntropy(psdGyro)
        present = isTremor(rms: gyroRmsDps, snr: gyroPeak.snrDb)
        if present {
            amplitudePpDeg = 2 * 2.0.squareRoot() * gyroRmsDps / (2 * .pi * gyroPeak.freq)
        }
        validPct = ok.isEmpty ? .nan : 100 * mean(ok.map { $0 ? 1 : 0 })
        let n = Int(C.dyskWindowS * fs)
        let frac = stride(from: 0, through: pa.count - n, by: n).compactMap { s -> Double? in
            let w = welch([Array(pa[s..<(s + n)])], fs)
            let tot = w.power(C.bandLoHz, C.bandHiHz)
            return tot > 0 ? w.power(C.dyskBand.0, C.dyskBand.1) / tot : nil
        }
        dyskinesiaFraction = mean(frac)
        course(gyro, ok, fs)
    }

    private mutating func course(_ gyro: Axes, _ ok: [Bool], _ fs: Double) {
        let sos = butter(.pass(C.tremorBand.0, C.tremorBand.1), fs)
        let y = gyro.map { filtfilt(sos, $0) }
        let n = Int(C.courseWindowS * fs), step = Int(C.courseStepS * fs)
        var rms: [Double] = [], freq: [Double] = []
        for s in stride(from: 0, through: ok.count - n, by: step) {
            let v = Array(ok[s..<(s + n)])
            if mean(v.map { $0 ? 1 : 0 }) < C.courseMinValid { continue }
            let pk = peak(welch(gyro.map { Array($0[s..<(s + n)]) }, fs))
            let r = rmsMagnitude(y.map { Array($0[s..<(s + n)]) }, valid: v)
            rms.append(r)
            if isTremor(rms: r, snr: pk.snrDb) { freq.append(pk.freq) }
        }
        guard !rms.isEmpty else { return }
        tremorTimePct = 100 * Double(freq.count) / Double(rms.count)
        rmsP90Dps = percentile(rms, 90)
        if freq.count > 1 { freqSdHz = std(freq) }
    }
}

public struct TappingMetrics {
    public var count = Double.nan
    public var freqHz = Double.nan
    public var amplitudeDeg = Double.nan
    public var decrementPct = Double.nan
    public var lastFirstRatio = Double.nan
    public var intervalCv = Double.nan
    public var halts = Double.nan
    public var peakVelDps = Double.nan

    public init(_ gyro: Axes, fs: Double = C.fs) {
        let sos = butter(.low(C.tapLowpassHz), fs)
        var pa = principalAxis(gyro.map { filtfilt(sos, centred($0)) })
        guard Double(pa.count) >= fs else { return }
        if pa.max()! < -pa.min()! { pa = pa.map { -$0 } }
        let scale = percentile(pa.map { abs($0) }, 95)
        guard scale > 0 else { return }
        let peaks = findPeaks(
            pa, distance: max(1, Int(C.tapMinDistanceS * fs)),
            prominence: C.tapProminenceFraction * scale)
        count = Double(peaks.count)
        guard peaks.count >= 3 else { return }
        // angular excursion per cycle: integral of |omega| between peaks / 2
        let pairs = Array(zip(peaks, peaks.dropFirst()))
        let amps = pairs.map { a, b in pa[a..<b].reduce(0) { $0 + abs($1) } / fs / 2 }
        let gaps = pairs.map { Double($1 - $0) / fs }
        let third = max(1, amps.count / 3)
        let first = mean(Array(amps.prefix(third))), last = mean(Array(amps.suffix(third)))
        let med = median(gaps)
        freqHz = Double(peaks.count - 1) * fs / Double(peaks.last! - peaks[0])
        amplitudeDeg = mean(amps)
        decrementPct = amplitudeDeg > 0 ? 100 * slope(amps) / amplitudeDeg : .nan
        lastFirstRatio = first > 0 ? last / first : .nan
        intervalCv = std(gaps) / mean(gaps)
        halts = Double(gaps.filter { $0 > C.haltFactor * med }.count)
        peakVelDps = mean(peaks.map { pa[$0] })
    }
}

/// Spectrum, peak and band RMS of the last seconds. Nil with too little data.
public struct LiveSpectrum {
    public var psd: Spectrum
    public var peak: Peak
    public var rms: Double

    public init?(_ samples: [Sample], gyro: Bool = true, fs: Double = C.fs) {
        guard samples.count >= 20, let arr = SensorArrays(samples, fs: fs),
            Double(arr.count) >= 2 * C.welchSegS * fs
        else { return nil }
        let x = (gyro ? arr.gyro : arr.acc).map(centred), ok = arr.valid(fs)
        psd = welch(x, fs, valid: ok)
        guard !psd.isEmpty else { return nil }
        peak = TremorCore.peak(psd)
        rms = bandRms(x, C.tremorBand, fs, valid: ok)
    }
}
