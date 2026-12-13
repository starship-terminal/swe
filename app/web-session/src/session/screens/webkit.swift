// The session view's layout checks and screens in WebKit, the engine of the Mac app's and the iPhone app's web views,
// with nothing to install: a WKWebView in an offscreen window, driven by the same checks as layout.mjs (Chrome).
//
//   pnpm exec vite --config src/session/screens/vite.config.ts &      # the screens page, port 5199
//   swift src/session/screens/webkit.swift <out-dir> [check ...]
//
// Each check loads a scene at a size, runs one of layout-checks.js's checks in the page, prints PASS or FAIL with what
// it measured, and saves a picture as <out-dir>/webkit-<check>.png. It exits 1 if any check failed. With no check named,
// every check runs. `SCREENS_URL` names the page (default http://localhost:5199/).
import AppKit
import WebKit

struct Check {
    let name: String
    let scene: String
    let width: CGFloat
    let height: CGFloat
    /** A function of `window.__layout` to run once the scene is ready: it returns `{ ok, ... }`. */
    let run: String
    /** Widths to step through before the check runs (a window dragged narrower), one step a frame. */
    var drag: [CGFloat] = []
}

let checks: [Check] = [
    Check(name: "answers-plan-queued-390x600", scene: "plan-approval-queued-open", width: 390, height: 600, run: "answers()"),
    Check(name: "answers-plan-queued-390x750", scene: "plan-approval-queued-open", width: 390, height: 750, run: "answers()"),
    Check(name: "answers-plan-queued-1280x800", scene: "plan-approval-queued-open", width: 1280, height: 800, run: "answers()"),
    Check(name: "answers-tool-queued-390x600", scene: "composer-approval-queued", width: 390, height: 600, run: "answers()"),
    Check(name: "answers-tool-queued-390x750", scene: "composer-approval-queued", width: 390, height: 750, run: "answers()"),
    Check(name: "page-fits-long-timeline-390x750", scene: "tasks-long", width: 390, height: 750, run: "pageFits()"),
    Check(name: "end-after-narrowing-1280-to-390", scene: "tasks-long", width: 1280, height: 800, run: "atEnd()",
          drag: stride(from: 1250, through: 390, by: -30).map { CGFloat($0) } + [390]),
]

let args = Array(CommandLine.arguments.dropFirst())
guard let outDir = args.first else {
    FileHandle.standardError.write("usage: swift webkit.swift <out-dir> [check ...]\n".data(using: .utf8)!)
    exit(2)
}
let wanted = Set(args.dropFirst())
let base = ProcessInfo.processInfo.environment["SCREENS_URL"] ?? "http://localhost:5199/"
let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let script = try String(contentsOf: here.appendingPathComponent("layout-checks.js"), encoding: .utf8)
try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)

@MainActor
final class Runner: NSObject {
    let outDir: String
    let base: String
    let script: String
    let window = NSWindow(contentRect: NSRect(x: -4000, y: -4000, width: 390, height: 600), styleMask: [.borderless], backing: .buffered, defer: false)
    let view: WKWebView
    var failed = false

    init(outDir: String, base: String, script: String) {
        self.outDir = outDir
        self.base = base
        self.script = script
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        view = WKWebView(frame: NSRect(x: 0, y: 0, width: 390, height: 600), configuration: config)
        super.init()
        window.contentView = view
        window.orderFrontRegardless()
    }

    func size(_ width: CGFloat, _ height: CGFloat) {
        window.setContentSize(NSSize(width: width, height: height))
        view.frame = NSRect(x: 0, y: 0, width: width, height: height)
    }

    func pause(_ seconds: Double) async {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
    }

    func eval(_ js: String) async -> Any? {
        do {
            return try await view.callAsyncJavaScript(js, arguments: [:], in: nil, contentWorld: .page)
        } catch {
            return "error: \(error)"
        }
    }

    func run(_ check: Check) async {
        size(check.width, check.height)
        view.load(URLRequest(url: URL(string: "\(base)?scene=\(check.scene)&theme=light")!))
        var ready = false
        for _ in 0..<100 where !ready {
            await pause(0.1)
            ready = (await eval("return window.__ready === true")) as? Bool ?? false
        }
        guard ready else {
            print("FAIL \(check.name): the scene was not ready after 10 seconds")
            failed = true
            return
        }
        await pause(0.5)
        _ = await eval(script)
        for width in check.drag {
            size(width, check.height - (check.width - width) / 15)
            await pause(0.016)
        }
        if !check.drag.isEmpty { await pause(0.6) }
        let result = await eval("return JSON.stringify(await window.__layout.\(check.run))") as? String ?? "{}"
        let ok = result.contains("\"ok\":true")
        if !ok { failed = true }
        print("\(ok ? "PASS" : "FAIL") \(check.name) (WebKit) \(result)")
        // An offscreen window draws no animation frames: what fades in (the dock, the tray) would be photographed at its first
        // frame, unseen. The picture is taken with every animation at its end; the check above ran on the page as it was.
        _ = await eval("const s = document.createElement(\"style\"); s.textContent = \"*, *::before, *::after { animation: none !important; transition: none !important; }\"; document.head.append(s)")
        await pause(0.2)
        let shot = WKSnapshotConfiguration()
        if let image = try? await view.takeSnapshot(configuration: shot),
           let tiff = image.tiffRepresentation,
           let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
            try? png.write(to: URL(fileURLWithPath: outDir).appendingPathComponent("webkit-\(check.name).png"))
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
Task { @MainActor in
    let runner = Runner(outDir: outDir, base: base, script: script)
    for check in checks where wanted.isEmpty || wanted.contains(check.name) {
        await runner.run(check)
    }
    exit(runner.failed ? 1 : 0)
}
app.run()
