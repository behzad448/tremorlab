import Foundation

/// Free-form JSON, for the payload of events. Files have the layout of the Mac version.
public enum JSONValue: Codable, Equatable, Sendable {
    case null, bool(Bool), number(Double), string(String)
    case array([JSONValue]), object([String: JSONValue])

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .bool(v) }
        else if let v = try? c.decode(Double.self) { self = .number(v) }
        else if let v = try? c.decode(String.self) { self = .string(v) }
        else if let v = try? c.decode([JSONValue].self) { self = .array(v) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let v): try c.encode(v)
        case .number(let v):
            if v == v.rounded(), Swift.abs(v) < 1e15 { try c.encode(Int64(v)) } else { try c.encode(v) }
        case .string(let v): try c.encode(v)
        case .array(let v): try c.encode(v)
        case .object(let v): try c.encode(v)
        }
    }

    public subscript(_ key: String) -> JSONValue {
        if case .object(let d) = self { return d[key] ?? .null }
        return .null
    }
    public var double: Double? { if case .number(let v) = self { return v } else { return nil } }
    public var int: Int? { double.map { Int($0) } }
    public var string: String? { if case .string(let v) = self { return v } else { return nil } }
    public var bool: Bool? { if case .bool(let v) = self { return v } else { return nil } }

    static func opt(_ v: Double?) -> JSONValue { v.map { .number($0) } ?? .null }

    /// Any Codable value as JSON.
    static func of<T: Encodable>(_ v: T) -> JSONValue {
        guard let d = try? JSONEncoder().encode(v) else { return .null }
        return (try? JSONDecoder().decode(JSONValue.self, from: d)) ?? .null
    }
    func decode<T: Decodable>(_ type: T.Type) -> T? {
        guard let d = try? JSONEncoder().encode(self) else { return nil }
        return try? JSONDecoder().decode(type, from: d)
    }
}

func rounded(_ v: Double, _ digits: Int) -> Double {
    let k = pow(10, Double(digits))
    return (v * k).rounded() / k
}
