import SwiftUI
import TremorCore
import WebKit

struct SessionsView: View {
    @Environment(AppModel.self) private var model
    @State private var sessions: [StoredSession] = []

    var body: some View {
        ScrollView {
            LazyVStack(spacing: 12) {
                if sessions.isEmpty {
                    Text("No session yet.").foregroundStyle(Palette.muted).padding(40)
                }
                ForEach(sessions) { s in Card { SessionRow(session: s) } }
                Text(
                    "Files app: On My iPad > TremorLab > sessions. Not part of iCloud backups. "
                        + "On the Mac: tremorlab import-ipad <file or folder>."
                )
                .font(.footnote).foregroundStyle(Palette.muted)
            }
            .padding(12)
        }
        .onChange(of: model.engine.active, initial: true) {
            let open = model.engine.recording?.dir
            sessions = StoredSession.list(AppModel.root).filter {
                $0.dir.standardizedFileURL != open?.standardizedFileURL
            }
        }
    }
}

struct SessionRow: View {
    @Environment(AppModel.self) private var model
    var session: StoredSession
    @State private var showing = false
    @State private var share: ShareItem?
    @State private var packing = false

    var body: some View {
        let m = session.meta
        let busy = model.writing.contains(session.dir.path)
        let ready = FileManager.default.fileExists(atPath: session.reportURL.path)
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(m.patient).font(.title3.weight(.bold))
                Text(pretty(m.protocol)).foregroundStyle(Palette.muted)
                Spacer()
                if m.simulated { Chip("Simulated", Palette.amber) }
                if m.ended.isEmpty { Chip("Interrupted", Palette.red) }
            }
            Text(
                "\(m.started.replacingOccurrences(of: "T", with: "  "))   medication \(m.medication)"
                    + (m.intraop.map { "   \($0.target), \($0.side.rawValue) arm" } ?? "   DBS \(m.dbs)")
            )
            .font(.subheadline.monospacedDigit()).foregroundStyle(Palette.muted)
            HStack {
                Button(busy ? "Writing report" : ready ? "Report" : "Write report") {
                    if ready { showing = true } else { model.report(session.dir) }
                }
                .buttonStyle(Pad(kind: .primary)).disabled(busy)
                Button(packing ? "Packing" : "Share data") { pack() }
                    .buttonStyle(Pad()).disabled(busy || packing)
            }
        }
        .sheet(isPresented: $showing) { ReportSheet(session: session) }
        .sheet(item: $share) { ShareSheet(url: $0.url).presentationDetents([.medium, .large]) }
    }

    /// The whole session folder as one zip file.
    private func pack() {
        packing = true
        let dir = session.dir
        let patient = session.meta.patient
        Task.detached(priority: .userInitiated) {
            let result = Result { try zipped(dir, name: "TremorLab_\(patient)_\(dir.lastPathComponent)") }
            await MainActor.run {
                packing = false
                switch result {
                case .success(let url): share = ShareItem(url: url)
                case .failure(let e): model.message = "Packing failed: \(e.localizedDescription)"
                }
            }
        }
    }
}

private func zipped(_ dir: URL, name: String) throws -> URL {
    let fm = FileManager.default
    let out = fm.temporaryDirectory.appending(path: "\(name).zip")
    var outer: NSError?
    var inner: Error?
    NSFileCoordinator().coordinate(readingItemAt: dir, options: .forUploading, error: &outer) { zip in
        do {
            if fm.fileExists(atPath: out.path) { try fm.removeItem(at: out) }
            try fm.copyItem(at: zip, to: out)
        } catch { inner = error }
    }
    if let e = outer ?? inner { throw e }
    return out
}

private struct ShareItem: Identifiable {
    var url: URL
    var id: String { url.path }
}

private struct ShareSheet: UIViewControllerRepresentable {
    var url: URL
    func makeUIViewController(context: Context) -> UIActivityViewController {
        let c = UIActivityViewController(activityItems: [url], applicationActivities: nil)
        c.completionWithItemsHandler = { _, _, _, _ in try? FileManager.default.removeItem(at: url) }
        return c
    }
    func updateUIViewController(_ c: UIActivityViewController, context: Context) {}
}

private struct ReportSheet: View {
    @Environment(\.dismiss) private var dismiss
    var session: StoredSession
    var body: some View {
        NavigationStack {
            ReportPage(url: session.reportURL, folder: session.dir)
                .navigationTitle("\(session.meta.patient)  \(session.dir.lastPathComponent)")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { dismiss() } }
        }
        .modifier(PageSize())
    }
}

private struct ReportPage: UIViewRepresentable {
    var url: URL
    var folder: URL
    func makeUIView(context: Context) -> WKWebView {
        let v = WKWebView()
        v.loadFileURL(url, allowingReadAccessTo: folder)
        return v
    }
    func updateUIView(_ v: WKWebView, context: Context) {}
}

private struct PageSize: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 18, *) { content.presentationSizing(.page) } else { content }
    }
}
