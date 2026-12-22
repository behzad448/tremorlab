import Foundation

/// Sensors that do not exist, for trying the app and for tests. The planted tremor of the
/// intraoperative scenarios follows the logged settings (right side treated).
public final class Simulator {
    public enum Scenario: String, CaseIterable, Sendable {
        case intraopPD = "intraop_pd"
        case intraopET = "intraop_et"
        case pdRest = "pd_rest_tremor"
        case etPostural = "et_postural"
        case tapping = "finger_tapping"
        case quiet
        public var title: String {
            switch self {
            case .intraopPD: "Intraop DBS, Parkinson disease (4.8 Hz)"
            case .intraopET: "Intraop DBS, essential tremor (6.5 Hz)"
            case .pdRest: "PD rest tremor, right (5 Hz)"
            case .etPostural: "ET postural, both arms (7 Hz)"
            case .tapping: "Finger tapping with decrement, right (3 Hz)"
            case .quiet: "No tremor"
            }
        }
        public var intraop: Bool { self == .intraopPD || self == .intraopET }
        public var nodes: Int { intraop ? 4 : 6 }
    }

    public let scenario: Scenario
    public private(set) var gain = 1.0
    private var k: [Int]
    private var rng: SeededRandom

    public init(_ scenario: Scenario, seed: UInt64 = 1) {
        self.scenario = scenario
        k = Array(repeating: 0, count: scenario.nodes)
        rng = SeededRandom(seed)
    }

    /// 30% less tremor after insertion; half of the rest is left at 1.5 mA.
    public static func plantedGain(_ stage: Stage, _ amplitude: Double) -> Double {
        (stage == .preInsertion ? 1 : 0.7) / (1 + pow(amplitude / 1.5, 3))
    }
    public func follow(_ stage: Stage, _ amplitude: Double) {
        gain = Self.plantedGain(stage, amplitude)
    }

    /// Frames of one sensor (1...) from the last call up to `t` seconds.
    public func frames(node: Int, until t: Double) -> [[UInt8]] {
        let end = Int(t * C.fs)
        defer { k[node - 1] = max(k[node - 1], end) }
        return k[node - 1] < end ? (k[node - 1]..<end).map { frame(node, Double($0) / C.fs) } : []
    }

    private func frame(_ node: Int, _ t: Double) -> [UInt8] {
        var v = (0..<9).map { $0 < 3 ? 0.003 * rng.normal() : $0 < 6 ? 0.3 * rng.normal() : 0 }
        v[2] += 1
        func tone(_ f: Double, _ a: Double, _ ph: Double = 0) -> Double { a * sin(2 * .pi * f * t + ph) }
        switch scenario {
        case .quiet: break
        case .pdRest where node == 2:
            v[3] += tone(5, 60)
            v[1] += tone(5, 0.1, .pi / 2)
        case .etPostural where node <= 2:
            v[4] += tone(7, 40, node == 1 ? 0 : 0.7)
            v[0] += tone(7, 0.08, node == 1 ? 0 : 0.7)
        case .tapping where node <= 2:
            let env = node == 2 ? 1 - 0.5 * t.truncatingRemainder(dividingBy: 20) / 20 : 1
            v[3] += tone(3, 300 * env)
            v[2] += tone(3, 0.5 * env)
        case .intraopPD, .intraopET:
            let (f, dps) = scenario == .intraopPD ? (4.8, 80.0) : (6.5, 60.0)
            let a = dps * (node % 2 == 0 ? gain : 0.4) * (node > 2 ? 1.3 : 1)
            v[3] += tone(f, a)
            v[1] += tone(f, a / 600, .pi / 2)
        default: break
        }
        return WitBLE.frame(
            zip(v, Sample.scale).map { Int16(max(-32768, min(32767, ($0 / $1).rounded()))) })
    }
}

/// Repeatable noise (SplitMix64, Box-Muller).
struct SeededRandom {
    private var s: UInt64
    init(_ seed: UInt64) { s = seed }
    private mutating func uniform() -> Double {
        s &+= 0x9E37_79B9_7F4A_7C15
        var z = s
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return (Double((z ^ (z >> 31)) >> 11) + 0.5) / 9_007_199_254_740_992
    }
    mutating func normal() -> Double {
        (-2 * log(uniform())).squareRoot() * cos(2 * .pi * uniform())
    }
}
