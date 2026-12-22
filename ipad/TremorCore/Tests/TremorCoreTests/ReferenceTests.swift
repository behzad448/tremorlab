import XCTest

@testable import TremorCore

/// The same signals must give the same numbers as the Python version (tools/ipad_export.py).
final class ReferenceTests: XCTestCase {
    static let dir = Bundle.module.resourceURL!.appendingPathComponent("Fixtures")
    static let expected = try! JSONDecoder().decode(
        JSONValue.self, from: Data(contentsOf: dir.appendingPathComponent("expected.json")))

    func records(_ name: String) throws -> [(run: Int, sample: Sample)] {
        Record.read(try Data(contentsOf: Self.dir.appendingPathComponent("\(name).bin")))
    }

    /// `null` in the reference stands for "not a number".
    func check(
        _ got: Double, _ want: JSONValue, _ what: String, rel: Double = 1e-6, line: UInt = #line
    ) {
        guard let w = want.double ?? want.bool.map({ $0 ? 1 : 0 }) else {
            XCTAssertEqual(want, .null, what, line: line)
            XCTAssertTrue(got.isNaN, "\(what): \(got), Python gives none", line: line)
            return
        }
        XCTAssertEqual(got, w, accuracy: max(1e-9, abs(w) * rel), what, line: line)
    }

    func testConstants() {
        for (k, v) in C.table {
            guard case .array(let a) = Self.expected["constants"][k] else {
                XCTFail("\(k) is not in constants.py")
                continue
            }
            XCTAssertEqual(v, a.map { $0.double! }, k)
        }
    }

    func testSignals() throws {
        guard case .object(let cases) = Self.expected["cases"] else { return XCTFail() }
        XCTAssertEqual(cases.count, 6)
        for (name, e) in cases {
            let arr = SensorArrays(try records(name).map(\.sample))!
            XCTAssertEqual(arr.count, e["n"].int, name)
            XCTAssertEqual(arr.nGaps, e["n_gaps"].int, name)
            check(arr.rateHz, e["rate_hz"], name)
            let m = TremorMetrics(arr), t = e["tremor"]
            for (k, v) in [
                ("gyro_peak_hz", m.gyroPeak.freq), ("gyro_peak_half_width_hz", m.gyroPeak.halfWidth),
                ("gyro_peak_power_ratio", m.gyroPeak.ratio), ("gyro_peak_snr_db", m.gyroPeak.snrDb),
                ("gyro_band_rms_dps", m.gyroRmsDps), ("tremor_amplitude_pp_deg", m.amplitudePpDeg),
                ("acc_peak_hz", m.accPeakHz), ("acc_band_rms_g", m.accRmsG),
                ("tremor_stability_index_hz", m.stabilityIndexHz), ("spectral_entropy", m.entropy),
                ("dyskinesia_band_fraction", m.dyskinesiaFraction),
                ("tremor_present", m.present ? 1 : 0), ("valid_data_pct", m.validPct),
                ("tremor_time_pct", m.tremorTimePct), ("tremor_rms_p90_dps", m.rmsP90Dps),
                ("tremor_freq_sd_hz", m.freqSdHz),
            ] { check(v, t[k], "\(name) \(k)") }
            guard case .array(let psd) = e["psd"] else { return XCTFail() }
            let mine = zip(m.psdGyro.f, m.psdGyro.p).filter { $0.0 >= 1 && $0.0 <= 15 }.map(\.1)
            XCTAssertEqual(mine.count, psd.count)
            for (a, b) in zip(mine, psd) { check(a, b, "\(name) psd") }
            let tap = TappingMetrics(arr.gyro), p = e["tapping"]
            for (k, v) in [
                ("tap_count", tap.count), ("tap_freq_hz", tap.freqHz), ("amp_mean_deg", tap.amplitudeDeg),
                ("decrement_slope_pct", tap.decrementPct), ("amp_last_first_ratio", tap.lastFirstRatio),
                ("interval_cv", tap.intervalCv), ("halts", tap.halts), ("peak_vel_dps", tap.peakVelDps),
            ] { check(v, p[k], "\(name) \(k)") }
            check(movementRms(arr, C.fs), e["movement_rms_dps"], "\(name) movement")
            let trial = trialMetrics(try records(name).map(\.sample), .rest, expectS: Double(arr.count) / 100)
            let r = e["trial_rest"]
            XCTAssertEqual(trial.quality, r["quality"].string, name)
            XCTAssertEqual(trial.movement, r["movement"].bool, name)
            check(trial.gyroRmsDps, r["gyro_rms_dps"], "\(name) trial rms")
            check(trial.peakHz, r["peak_hz"], "\(name) trial peak")
            check(trial.validPct, r["valid_data_pct"], "\(name) trial valid")
        }
    }

    func testIntraopSession() throws {
        let e = Self.expected["intraop"]
        let events = e["events"].decode([Event].self)!
        let battery = ProtocolSpec.named("intraop_pd")!
        let kinds = Dictionary(uniqueKeysWithValues: battery.tasks.map { ($0.name, $0.analysis) })
        var got = trials(from: events)
        let rows = Dictionary(grouping: try records("intraop"), by: \.run)
        for i in got.indices {
            got[i].metrics = trialMetrics(
                rows[i]!.map(\.sample), kinds[got[i].task]!, expectS: got[i].t1 - got[i].t0)
        }
        assess(&got, kinds: kinds, washoutS: 20)
        guard case .array(let want) = e["trials"], case .array(let ins) = e["insertion"],
            case .array(let doses) = e["doses"]
        else { return XCTFail() }
        XCTAssertEqual(got.count, want.count)
        for (g, w) in zip(got, want) {
            XCTAssertEqual(g.trial, w["trial"].int)
            XCTAssertEqual(g.status, w["status"].string, g.tag)
            XCTAssertEqual(g.reference, w["ref"].int, g.tag)
            XCTAssertEqual(g.accepted, w["accepted"].bool, g.tag)
            XCTAssertEqual(g.corrected, w["corrected"].bool, g.tag)
            XCTAssertEqual(.array(g.flags.map { .string($0) }), w["flags"], g.tag)
            check(g.stim.amplitude, w["amplitude"], g.tag)
            check(g.reductionPct, w["reduction_pct"], g.tag, rel: 1e-5)
            check(g.logRatio, w["log_ratio"], g.tag, rel: 1e-5)
            check(g.metrics!.gyroRmsDps, w["rms"], g.tag)
        }
        XCTAssertEqual(got[3].score, Score(scale: "MDS-UPDRS", item: "3.17", value: 2))
        let insertion = insertionEffects(got, kinds: kinds, washoutS: 20)
        XCTAssertEqual(insertion.count, ins.count)
        for (g, w) in zip(insertion, ins) {
            XCTAssertEqual(g.stage.rawValue, w["stage"].string)
            XCTAssertEqual(g.pre?.trial, w["pre_trial"].int)
            XCTAssertEqual(g.post.trial, w["post_trial"].int)
            XCTAssertEqual(g.status, w["status"].string)
            check(g.reductionPct, w["reduction_pct"], "insertion", rel: 1e-5)
        }
        let dose = doseResponses(got, sideEffects(from: events), coreTask: battery.coreTask.name)
        XCTAssertEqual(dose.count, doses.count)
        for (g, w) in zip(dose, doses) {
            XCTAssertEqual(g.stim.cathode, w["cathode"].string)
            XCTAssertEqual(g.effects.count, w["n_effects"].int)
            check(g.maxTested, w["max_tested"], "max")
            check(g.sideEffectThreshold, w["side_effect_threshold"], "threshold")
            check(g.window, w["window"], "window")
            check(g.thresholds[0].amplitude, w["amp_50"], "amp_50")
            check(g.thresholds[1].amplitude, w["amp_75"], "amp_75")
            XCTAssertEqual(g.thresholds[0].held, w["held_50"].bool)
            guard case .array(let curve) = w["curve"] else { return XCTFail() }
            XCTAssertEqual(g.curve.count, curve.count)
            for (a, b) in zip(g.curve, curve) {
                guard case .array(let c) = b else { return XCTFail() }
                check(a.amplitude, c[0], "curve")
                check(a.reduction, c[1], "curve", rel: 1e-5)
            }
        }
    }
}
