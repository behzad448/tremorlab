import Foundation

/// WitMotion Bluetooth 5 protocol (WT9011DCL-BT50 and the other WT901 BLE sensors).
/// The identifiers are WitMotion's own and end in 9A34FB. The Bluetooth base UUID ends in
/// 9B34FB, so the 16-bit short form (FFE5) does not match them.
public enum WitBLE {
    public static let service = "0000FFE5-0000-1000-8000-00805F9A34FB"
    public static let notify = "0000FFE4-0000-1000-8000-00805F9A34FB"
    public static let write = "0000FFE9-0000-1000-8000-00805F9A34FB"

    public static let unlock: [UInt8] = [0xFF, 0xAA, 0x69, 0x88, 0xB5]
    /// 100 samples per second. Not saved to the sensor; sent again after every connection.
    public static let rate100Hz: [UInt8] = [0xFF, 0xAA, 0x03, 0x09, 0x00]
    public static let readBattery: [UInt8] = [0xFF, 0xAA, 0x27, 0x64, 0x00]

    /// Percent from the battery register, from WitMotion's table (hundredths of a volt). Their
    /// example reads 840 for a full battery, about twice the table's scale, so both are accepted.
    public static func batteryPercent(_ reg: Int) -> Int {
        let raw = reg > 500 ? reg / 2 : reg
        let table = [
            (396, 100), (393, 90), (387, 75), (382, 60), (379, 50), (377, 40), (373, 30),
            (370, 20), (368, 15), (350, 10), (340, 5),
        ]
        return table.first { raw >= $0.0 }?.1 ?? 0
    }

    public static func frame(_ raw: [Int16]) -> [UInt8] {
        [0x55, 0x61] + raw.flatMap { [UInt8(truncatingIfNeeded: $0), UInt8(truncatingIfNeeded: $0 >> 8)] }
    }
}

/// 20-byte frames out of a byte stream: 55 61 = motion, 55 71 = register reply.
public struct WitParser {
    public enum Frame: Equatable {
        case motion([Int16])
        case registers(start: Int, [Int16])
    }
    private var buf: [UInt8] = []
    public private(set) var skipped = 0

    public init() {}

    public mutating func feed(_ data: [UInt8]) -> [Frame] {
        // Frames start at packet boundaries. If the last packet left half a frame and this one
        // starts a new frame, the rest was lost.
        if !buf.isEmpty, data.count >= 20, data[0] == 0x55, data[1] == 0x61 || data[1] == 0x71 {
            skipped += buf.count
            buf = []
        }
        buf += data
        var out: [Frame] = []
        var i = 0
        while buf.count - i >= 20 {
            guard buf[i] == 0x55, buf[i + 1] == 0x61 || buf[i + 1] == 0x71 else {
                i += 1
                skipped += 1
                continue
            }
            let v = (1..<10).map { k in
                Int16(bitPattern: UInt16(buf[i + 2 * k]) | UInt16(buf[i + 2 * k + 1]) << 8)
            }
            out.append(buf[i + 1] == 0x61 ? .motion(v) : .registers(start: Int(v[0]), Array(v[1...])))
            i += 20
        }
        buf.removeFirst(i)
        return out
    }
}

/// Arrival times of one sensor. Packets of one radio burst are handed over within a few
/// milliseconds of each other; they get one common time, which the analysis spreads back over
/// the sample period.
public struct BurstClock {
    static let burstNs: Int64 = 4_000_000
    private var start: Int64 = .min
    private var last: Int64 = .min

    public init() {}

    public mutating func stamp(_ ns: Int64) -> Int64 {
        if last == .min || ns - last > Self.burstNs { start = ns }
        last = ns
        return start
    }
}

/// Rate, gaps and the last seconds of one sensor.
public final class SensorStream {
    static let capacity = 3000
    public private(set) var samples: [Sample] = []  // up to 2 x capacity, oldest first
    public private(set) var total = 0
    public private(set) var gaps = 0
    private var parser = WitParser()
    private var clock = BurstClock()
    public private(set) var batteryPct: Int?
    public let node: Int

    public init(node: Int) { self.node = node }

    /// Bytes as received. Returns the new samples.
    public func feed(_ data: [UInt8], ns: Int64) -> [Sample] {
        var out: [Sample] = []
        for f in parser.feed(data) {
            switch f {
            case .motion(let raw):
                out.append(Sample(node: node, ns: clock.stamp(ns), raw: raw))
            case .registers(let start, let v):
                if start == 0x64 { batteryPct = WitBLE.batteryPercent(Int(v[0])) }
            }
        }
        for s in out {
            // radio delays up to 100 ms are normal and not a loss
            if let l = samples.last, s.ns - l.ns > 100_000_000 { gaps += 1 }
            samples.append(s)
        }
        total += out.count
        if samples.count >= 2 * Self.capacity { samples.removeFirst(samples.count - Self.capacity) }
        return out
    }

    public func last(_ seconds: Double, now: Int64) -> ArraySlice<Sample> {
        let cut = now - Int64(seconds * 1e9)
        var i = samples.count
        while i > 0 && samples[i - 1].ns >= cut { i -= 1 }
        return samples[i...]
    }

    /// Samples per second over the last 2 s, 0 for a silent sensor.
    public func rate(now: Int64) -> Double {
        let s = last(2, now: now)
        guard let a = s.first, let b = s.last, now - b.ns < 1_000_000_000, b.ns > a.ns else { return 0 }
        // the first burst marks the start of the span
        return Double(s.drop { $0.ns == a.ns }.count) * 1e9 / Double(b.ns - a.ns)
    }
}
