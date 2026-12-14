// The session view's layout checks and screens in WebKit, the engine of the Mac app's and the iPhone app's web views,
// with nothing to install: a WKWebView in an offscreen window, driven by the same checks as layout.mjs (Chrome).
//
//   pnpm exec vite --config src/session/screens/vite.config.ts &      # the screens page, port 5199
//   swift src/session/screens/webkit.swift <out-dir> [check ...]          # the named checks (every one when none is named)
//   swift src/session/screens/webkit.swift <out-dir> --grid [state ...]   # the room grid (room.ts), as layout.mjs --grid
//
// The grid runs in `WEBKIT_JOBS` web views at once (default 4), each in its own offscreen window and web process: an
// offscreen view's timers are throttled, so one view at a time spends most of its run waiting.
//
// Each check loads a scene at a size, runs one of layout-checks.js's checks in the page, prints PASS or FAIL with what
// it measured, and saves a picture as <out-dir>/webkit-<check>.png (in the grid: of each size where a cell failed). It
// exits 1 if any check failed. `SCREENS_URL` names the page (default http://localhost:5199/).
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
    // The keyboard up (review of PR 2044, 2026-12-13): the same named cells as layout.mjs.
    room("room-tool-q8-open-375x603-kb260", "q8-open", "tool", 375, 603, 260, 0, "empty"),
    room("room-plan-q1-open-390x600-kb336", "q1-open", "plan", 390, 600, 336, 34, "empty"),
    room("room-plan-q8-open-375x603-kb336", "q8-open", "plan", 375, 603, 336, 34, "empty"),
    room("room-tool-q1-390x664-kb336", "q1", "tool", 390, 664, 336, 34, "empty"),
    room("room-tool-q1-375x667-kb336", "q1", "tool", 375, 667, 336, 34, "empty"),
    room("room-error-plan-375x603-kb260", "q1-open", "error-plan", 375, 603, 260, 0, "one"),
    room("room-error-plan-390x664-kb336", "q1-open", "error-plan", 390, 664, 336, 34, "one"),
    room("room-orphan-375x603-kb260", "q1", "orphan", 375, 603, 260, 0, "empty"),
    room("room-orphan-375x667-kb336", "q1", "orphan", 375, 667, 336, 34, "empty"),
    room("room-long-draft-390x844-kb336", "none", "none", 390, 844, 336, 34, "long"),
    room("room-long-draft-390x753-kb336", "none", "none", 390, 753, 336, 34, "long"),
    room("room-long-draft-375x603-kb260", "none", "none", 375, 603, 260, 0, "long"),
    room("room-plan-q1-open-long-draft-390x753-kb336", "q1-open", "plan", 390, 753, 336, 34, "long"),
    room("room-tool-q8-open-long-draft-390x844-kb336", "q8-open", "tool", 390, 844, 336, 34, "long"),
    room("room-choice6-q8-open-390x753-kb336", "q8-open", "choice6", 390, 753, 336, 34, "empty"),
    room("room-edit-plan-375x603-kb260", "q1-open", "plan+edit", 375, 603, 260, 0, "one"),
    // Second review (2026-12-13): an editor in the tray with the keyboard up, a strip counted twice, a 20 px root font.
    room("room-edit-plan-q3-390x844-kb336", "q3-open", "plan+edit", 390, 844, 336, 34, "empty"),
    room("room-edit-plan-q3-375x667-kb260", "q3-open", "plan+edit", 375, 667, 260, 0, "empty"),
    room("room-edit-tool-q8-390x844-kb336", "q8-open", "tool+edit", 390, 844, 336, 34, "empty"),
    room("room-orphan-strip-once-375x603-kb260", "q1", "orphan", 375, 603, 260, 0, "empty"),
    room("room-plan-q1-font20-375x667-kb260", "q1", "plan", 375, 667, 260, 0, "one", font: 20),
    room("room-send-menu-390x600", "q1-open", "send-menu", 390, 600, 0, 34, nil),
    room("room-send-menu-390x664", "q1-open", "send-menu", 390, 664, 0, 34, nil),
    room("room-choice2-375x667", "none", "choice2", 375, 667, 0, 34, "empty"),
    room("room-choice2-390x844", "none", "choice2", 390, 844, 0, 34, "empty"),
    room("room-choice2-375x667-kb336", "none", "choice2", 375, 667, 336, 0, "empty"),
    room("room-choice2-390x844-font20", "none", "choice2", 390, 844, 0, 34, "one", font: 20),
    room("room-edit-choice6-q8-390x844-kb260", "q8-open", "choice6+edit", 390, 844, 260, 0, "empty"),
    room("room-choice6-font20-320x568-kb260", "none", "choice6", 320, 568, 260, 0, "one", font: 20),
    Check(name: "room-two-editors-q8-390x844-kb260", scene: "composer-empty", width: 390, height: 844, run: "twoEditors(260, 0)"),
    Check(name: "room-two-editors-q8-375x667-kb336", scene: "composer-empty", width: 375, height: 667, run: "twoEditors(336, 0)"),
]

/** The scene a room state is built over: the plan ones start from the plan approval (as layout-checks.js's sceneFor). */
func sceneFor(_ request: String) -> String {
    ["plan", "error-plan", "orphan", "send-menu"].contains(String(request.split(separator: "+").first ?? "")) ? "plan-approval" : "composer-empty"
}

/** A named cell of the room grid: a state at one size, keyboard (kb), home indicator (safe) and draft. */
func room(_ name: String, _ tray: String, _ request: String, _ width: CGFloat, _ height: CGFloat, _ kb: Int, _ safe: Int, _ draft: String?, font: Int = 16) -> Check {
    let quoted = draft.map { "\"\($0)\"" } ?? "null"
    return Check(name: name, scene: sceneFor(request), width: width, height: height, run: "room(\"\(tray)\", \"\(request)\", \(kb), \(safe), \(quoted), \(font))")
}

let args = Array(CommandLine.arguments.dropFirst())
guard let outDir = args.first else {
    FileHandle.standardError.write("usage: swift webkit.swift <out-dir> [check ...]\n".data(using: .utf8)!)
    exit(2)
}
let grid = args.contains("--grid")
let wanted = Set(args.dropFirst().filter { !$0.hasPrefix("--") })
let base = ProcessInfo.processInfo.environment["SCREENS_URL"] ?? "http://localhost:5199/"
let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let script = try String(contentsOf: here.appendingPathComponent("layout-checks.js"), encoding: .utf8)
try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)

@MainActor
final class Runner: NSObject {
    let outDir: String
    let base: String
    let script: String
    let window: NSWindow
    let view: WKWebView
    var failed = false

    init(outDir: String, base: String, script: String, slot: Int = 0) {
        self.outDir = outDir
        self.base = base
        self.script = script
        window = NSWindow(contentRect: NSRect(x: -4000 - CGFloat(slot) * 1400, y: -4000, width: 390, height: 600), styleMask: [.borderless], backing: .buffered, defer: false)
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

    /** Loads a scene and the checks. False when it never got ready. */
    func load(_ scene: String, _ width: CGFloat, _ height: CGFloat, still: Bool = false) async -> Bool {
        size(width, height)
        view.load(URLRequest(url: URL(string: "\(base)?scene=\(scene)&theme=light")!))
        var ready = false
        for _ in 0..<100 where !ready {
            await pause(0.1)
            ready = (await eval("return window.__ready === true")) as? Bool ?? false
        }
        guard ready else { return false }
        await pause(0.5)
        // An offscreen window draws no animation frames, so what fades in or slides open would be measured (and
        // photographed) at its first frame. The grid's cells run with every animation at its end.
        if still { _ = await eval(stillStyle) }
        _ = await eval(script)
        return true
    }

    // With it, scroll bars as a phone has them: a Mac's overlay scroll bar, while it shows (after a scroll or a resize), takes a
    // press at the right edge of a scroll area (a choice's corner under it reads as covered); a phone's never does. The grid's
    // sizes are all phones.
    let stillStyle = "const s = document.createElement(\"style\"); s.textContent = \"*, *::before, *::after { animation: none !important; transition: none !important; } ::-webkit-scrollbar { width: 0; height: 0; }\"; document.head.append(s)"

    func snapshot(_ name: String) async {
        let shot = WKSnapshotConfiguration()
        if let image = try? await view.takeSnapshot(configuration: shot),
           let tiff = image.tiffRepresentation,
           let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
            try? png.write(to: URL(fileURLWithPath: outDir).appendingPathComponent("webkit-\(name).png"))
        }
    }

    var passed = 0
    var failures = 0

    var ruleD: [String] = []
    var short: [String] = []

    /** The grid as layout-checks.js lists it: its sizes, insets, drafts and fonts, and every state with its drafts. */
    func readGrid() async -> (sizes: [[Double]], insets: String, fonts: String, states: [(String, String, String)])? {
        guard await load("composer-empty", 390, 844, still: true),
              let plan = await eval("return JSON.stringify(window.__layout.GRID)") as? String,
              let g = try? JSONSerialization.jsonObject(with: Data(plan.utf8)) as? [String: Any],
              let sizes = g["sizes"] as? [[Double]], let insets = g["insets"], let drafts = g["drafts"] as? [String],
              let trays = g["trays"] as? [String], let requests = g["requests"] as? [String], let extra = g["extra"] as? [[Any]]
        else { return nil }
        let json = { (value: Any) in String(data: try! JSONSerialization.data(withJSONObject: value), encoding: .utf8)! }
        var states: [(String, String, String)] = []
        for tray in trays { for request in requests { states.append((tray, request, json(drafts))) } }
        for e in extra { states.append((e[0] as! String, e[1] as! String, json(e[2]))) }
        return (sizes, json(insets), json(g["fonts"] ?? [String: Any]()), states)
    }

    /** Its share of the grid's states: one load per state, then every size, keyboard, home indicator, draft and font on it. */
    func runGrid(sizes: [[Double]], insets: String, fonts: String, states: [(String, String, String)]) async {
        for (tray, request, draftsJSON) in states {
            let state = "\(request)-\(tray)"
            guard await load(sceneFor(request), 390, 844, still: true) else {
                print("FAIL \(state): the scene was not ready")
                failures += 1
                continue
            }
            // A setup or a check that throws is a failure, never an empty result.
            let made = await eval("await window.__layout.setup(\"\(tray)\", \"\(request)\"); return \"made\"") as? String
            guard made == "made" else {
                print("FAIL \(state) (WebKit) the setup threw: \(made ?? "no result")")
                failures += 1
                continue
            }
            for s in sizes {
                size(CGFloat(s[0]), CGFloat(s[1]))
                await pause(0.15)
                let out = await eval("return JSON.stringify(await window.__layout.cells(\(insets), \(draftsJSON), \(fonts)))") as? String ?? ""
                guard let cells = (try? JSONSerialization.jsonObject(with: Data(out.utf8)) as? [[String: Any]]), !cells.isEmpty else {
                    print("FAIL \(state) \(Int(s[0]))x\(Int(s[1])) (WebKit) the check threw: \(out.prefix(300))")
                    failures += 1
                    continue
                }
                var any = false
                for cell in cells {
                    let name = "\(state) \(Int(s[0]))x\(Int(s[1])) kb\(cell["kb"] ?? 0) safe\(cell["safe"] ?? 0) draft-\(cell["draft"] as? String ?? "kept") font\(cell["font"] ?? 16)"
                    if cell["scrolls"] as? Bool == true { ruleD.append(name) }
                    if let parts = cell["short"] as? [String], !parts.isEmpty { short.append("\(name): \(parts.joined(separator: ", "))") }
                    if cell["ok"] as? Bool == true { passed += 1 } else {
                        failures += 1
                        any = true
                        print("FAIL \(name) (WebKit) \((cell["fails"] as? [String] ?? []).joined(separator: "; "))")
                    }
                }
                if any { await snapshot("\(state)-\(Int(s[0]))x\(Int(s[1]))") }
            }
        }
    }

    func run(_ check: Check) async {
        guard await load(check.scene, check.width, check.height, still: check.run.hasPrefix("room(") || check.run.hasPrefix("twoEditors(")) else {
            print("FAIL \(check.name): the scene was not ready after 10 seconds")
            failed = true
            return
        }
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
        _ = await eval(stillStyle)
        await pause(0.2)
        await snapshot(check.name)
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
Task { @MainActor in
    if grid {
        let jobs = max(1, Int(ProcessInfo.processInfo.environment["WEBKIT_JOBS"] ?? "") ?? 4)
        let runners = (0..<jobs).map { Runner(outDir: outDir, base: base, script: script, slot: $0) }
        guard let plan = await runners[0].readGrid() else {
            print("FAIL the grid could not be read")
            exit(1)
        }
        // A name that matches nothing (misspelled, or a check the other runner has) fails the run.
        let known = Set(plan.states.map { "\($0.1)-\($0.0)" })
        let unknown = wanted.subtracting(known).sorted()
        for name in unknown { print("FAIL \(name) (WebKit) no such grid state") }
        let states = plan.states.filter { wanted.isEmpty || wanted.contains("\($0.1)-\($0.0)") }
        // Each view takes every `jobs`-th state; they run at once, each in its own web process.
        await withTaskGroup(of: Void.self) { group in
            for (i, runner) in runners.enumerated() {
                let share = states.enumerated().filter { $0.offset % jobs == i }.map(\.element)
                group.addTask { @MainActor in await runner.runGrid(sizes: plan.sizes, insets: plan.insets, fonts: plan.fonts, states: share) }
            }
        }
        let passed = runners.reduce(0) { $0 + $1.passed }
        let failures = runners.reduce(0) { $0 + $1.failures } + unknown.count
        let ruleD = runners.flatMap(\.ruleD).sorted()
        let short = runners.flatMap(\.short).sorted()
        print("rule D (the area above the bar scrolls) in \(ruleD.count) cells\(ruleD.isEmpty ? "" : ":\n  " + ruleD.joined(separator: "\n  "))")
        print("too short to hold a part whole (reached by scrolling) in \(short.count) cells\(short.isEmpty ? "" : ":\n  " + short.joined(separator: "\n  "))")
        print("WebKit: \(passed) passed, \(failures) failed")
        exit(failures > 0 ? 1 : 0)
    }
    let runner = Runner(outDir: outDir, base: base, script: script)
    for name in wanted.subtracting(Set(checks.map(\.name))).sorted() {
        print("FAIL \(name) (WebKit) no such check")
        runner.failed = true
    }
    for check in checks where wanted.isEmpty || wanted.contains(check.name) {
        await runner.run(check)
    }
    exit(runner.failed ? 1 : 0)
}
app.run()
