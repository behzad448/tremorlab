import SwiftUI

/// Colours of the Mac version.
enum Palette {
    static let bg = Color(hex: 0x0B1220)
    static let panel = Color(hex: 0x111A2B)
    static let panel2 = Color(hex: 0x16213A)
    static let border = Color(hex: 0x22304A)
    static let text = Color(hex: 0xE6EDF7)
    static let muted = Color(hex: 0x93A2BC)
    static let accent = Color(hex: 0x38A8F5)
    static let green = Color(hex: 0x4ADE80)
    static let amber = Color(hex: 0xF5B942)
    static let red = Color(hex: 0xF87171)
    static let channels: [Color] = [accent, green, amber, Color(hex: 0xC084FC), red, Color(hex: 0x2DD4BF)]
    static func channel(_ node: Int) -> Color { channels[(node - 1) % channels.count] }
}

extension Color {
    init(hex: UInt32) {
        self.init(
            red: Double(hex >> 16 & 0xFF) / 255, green: Double(hex >> 8 & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255)
    }
}

struct Card<Content: View>: View {
    var title: String?
    var active = false
    @ViewBuilder var content: Content

    init(_ title: String? = nil, active: Bool = false, @ViewBuilder content: () -> Content) {
        self.title = title
        self.active = active
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title {
                Text(title).font(.subheadline.weight(.semibold)).foregroundStyle(Palette.muted)
                    .accessibilityAddTraits(.isHeader)
            }
            content
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12).stroke(active ? Palette.accent : Palette.border))
    }
}

/// Buttons are at least 48 points high, for use with gloves and at arm's length.
struct Pad: ButtonStyle {
    enum Kind { case plain, primary, danger, warning }
    var kind = Kind.plain
    var wide = true
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration c: Configuration) -> some View {
        let tint: Color =
            switch kind {
            case .plain: Palette.panel2
            case .primary: Palette.accent
            case .danger: Palette.red
            case .warning: Palette.amber
            }
        c.label
            .font(.body.weight(.semibold))
            .multilineTextAlignment(.center)
            .foregroundStyle(kind == .plain ? Palette.text : Palette.bg)
            .padding(.horizontal, 12).padding(.vertical, 6)
            .frame(maxWidth: wide ? .infinity : nil, minHeight: 48)
            .background(tint, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(kind == .plain ? Palette.border : .clear))
            .opacity(!enabled ? 0.35 : c.isPressed ? 0.6 : 1)
            .contentShape(Rectangle())
    }
}

struct Chip: View {
    var text: String
    var color: Color
    init(_ text: String, _ color: Color = Palette.muted) {
        self.text = text
        self.color = color
    }
    var body: some View {
        Text(text).font(.footnote.weight(.semibold)).foregroundStyle(color)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(color.opacity(0.16), in: Capsule())
            .lineLimit(1)
    }
}

struct Field<Content: View>: View {
    var label: String
    @ViewBuilder var content: Content
    init(_ label: String, @ViewBuilder content: () -> Content) {
        self.label = label
        self.content = content()
    }
    var body: some View {
        HStack {
            Text(label).foregroundStyle(Palette.muted)
            Spacer(minLength: 12)
            content
        }
        .frame(minHeight: 44)
    }
}

/// Label, then a segmented choice.
struct Choice<T: Hashable>: View {
    var label: String
    var options: [T]
    var title: (T) -> String
    @Binding var value: T
    var body: some View {
        Field(label) {
            Picker(label, selection: $value) {
                ForEach(options, id: \.self) { Text(title($0)).tag($0) }
            }
            .pickerStyle(.segmented)
            .frame(maxWidth: 320)
        }
    }
}

func clockText(_ s: Double) -> String {
    let n = Int(max(0, s))
    return String(format: "%d:%02d", n / 60, n % 60)
}
