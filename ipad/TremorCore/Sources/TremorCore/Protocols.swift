import Foundation

public enum Analysis: String, Codable, Sendable {
    case rest = "tremor_rest"
    case postural = "tremor_postural"
    case kinetic = "tremor_kinetic"
    case orthostatic = "tremor_orthostatic"
    case free = "tremor_free"
    case tapping = "brady_tapping"
    case gait
    case none

    public var isTremor: Bool { rawValue.hasPrefix("tremor") }
}

public enum Side: String, Codable, CaseIterable, Sendable {
    case left, right
    var prefix: String { self == .left ? "L " : "R " }
}

public struct TaskSpec: Codable, Equatable, Sendable {
    public var name: String
    public var prompt: String
    public var duration_s: Double  // 0: open-ended
    public var analysis: Analysis
    public var optional: Bool
    public var side: String  // "left", "right" or ""
    public var core: Bool

    public var openEnded: Bool { duration_s <= 0 }
    public var title: String { pretty(name) }
}

public struct IntraopSettings: Codable, Equatable, Sendable {
    public var targets: [String]
    public var amplitude_step: Double
    public var amplitude_unit: String
    public var pulse_width_us: Double
    public var frequency_hz: Double
    public var washout_min_s: Double
}

public struct ProtocolSpec: Codable, Equatable, Sendable {
    public var name: String
    public var description: String
    public var sensor_template: String
    public var tasks: [TaskSpec]
    public var intraop: IntraopSettings?

    public var coreTask: TaskSpec { tasks.first { $0.core } ?? tasks[0] }
    public var totalS: Double { tasks.reduce(0) { $0 + $1.duration_s } }
    public var title: String { pretty(name) }

    /// Generated from the Mac version's YAML files by `tools/ipad_export.py`.
    public static let all: [ProtocolSpec] = {
        guard let url = Bundle.module.url(forResource: "protocols", withExtension: "json"),
            let data = try? Data(contentsOf: url),
            let list = try? JSONDecoder().decode([ProtocolSpec].self, from: data)
        else { fatalError("protocols.json is missing or damaged") }
        return list
    }()
    public static var timed: [ProtocolSpec] { all.filter { $0.intraop == nil } }
    public static var batteries: [ProtocolSpec] { all.filter { $0.intraop != nil } }
    public static func named(_ name: String) -> ProtocolSpec? { all.first { $0.name == name } }
}

public func pretty(_ name: String) -> String {
    let s = name.replacingOccurrences(of: "_", with: " ")
    return s.prefix(1).uppercased() + s.dropFirst()
}

public let unusedSite = "unused"
public let siteTemplates: [String: [String]] = [
    "default": ["L wrist", "R wrist", "L ankle", "R ankle", "sternum", "head"],
    "tapping": ["L index", "R index", "L ankle", "R ankle", "sternum", "head"],
    "intraop": ["L hand", "R hand", "L index", "R index", unusedSite, unusedSite],
]
public let siteChoices = Set(siteTemplates.values.joined()).sorted()

/// Pseudonyms only: 1-32 letters, digits, _ or -. They name the session folder.
public func isPseudonym(_ s: String) -> Bool {
    s.range(of: "^[A-Za-z0-9_-]{1,32}$", options: .regularExpression) != nil
}
