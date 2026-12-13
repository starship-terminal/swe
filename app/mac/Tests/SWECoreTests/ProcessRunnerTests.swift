import Foundation
import Testing
@testable import SWECore

/// The real runner against /bin/sh, so pipe handling is exercised for real.
@Suite struct ProcessRunnerTests {
    let env = ["PATH": "/usr/bin:/bin"]

    @Test func returnsStatusStdoutAndStderr() async throws {
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let result = try await runner.run(["-c", "printf '{\"a\":1}'; printf oops >&2; exit 3"])
        #expect(result.status == 3)
        #expect(String(decoding: result.stdout, as: UTF8.self) == #"{"a":1}"#)
        #expect(result.stderr == "oops")
    }

    @Test func drainsOutputLargerThanThePipeBuffer() async throws {
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let result = try await runner.run(["-c", "head -c 300000 /dev/zero | tr '\\\\0' x"])
        #expect(result.status == 0)
        #expect(result.stdout.count == 300_000)
    }

    @Test func manyRunsInARowAllComplete() async throws {
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        for i in 0..<20 {
            let result = try await runner.run(["-c", "echo \(i)"])
            #expect(String(decoding: result.stdout, as: UTF8.self) == "\(i)\n")
        }
    }

    @Test func aMissingExecutableIsNotInstalled() async throws {
        let runner = ProcessRunner(executable: "/nonexistent/swe", environment: env)
        let result = try await runner.run(["--json"])
        // /usr/bin/env reports the missing program with exit 127.
        #expect(result.status == 127)
    }

    @Test func aPathHoldingAnEqualsSignStillRuns() async throws {
        // env(1) would read `…/a=b/swe` as an assignment and never start it.
        let temp = try TempDir()
        let folder = temp.url.appendingPathComponent("a=b", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        // `swe` is a link to /bin/echo, so it prints its argument. A script
        // written here would be a fresh executable, and macOS checks one
        // before its first run: on a loaded machine that held a stub in
        // `_dyld_start` for minutes.
        let script = folder.appendingPathComponent("swe")
        try FileManager.default.createSymbolicLink(at: script, withDestinationURL: URL(fileURLWithPath: "/bin/echo"))
        let runner = ProcessRunner(executable: script.path, environment: env)
        let result = try await runner.run(["--json"])
        #expect(result.status == 0)
        #expect(String(decoding: result.stdout, as: UTF8.self) == "--json\n")
    }

    @Test func aMissingPathHoldingAnEqualsSignIsStillNotInstalled() async throws {
        let missing = "/nonexistent/a=b/swe"
        let runner = ProcessRunner(executable: missing, environment: env)
        let result = try await runner.run(["--json"])
        #expect(result.status == 127)
        #expect(SweClient.envNotFoundName(result.stderr) == missing)
    }
}

@Suite struct ProcessRunnerOrderingTests {
    let env = ["PATH": "/usr/bin:/bin"]

    @Test func manySmallWritesArriveCompleteAndInOrder() async throws {
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let script = "i=1; while [ $i -le 3000 ]; do echo line$i; echo err$i >&2; i=$((i+1)); done"
        let expectedOut = (1...3000).map { "line\($0)\n" }.joined()
        let expectedErr = (1...3000).map { "err\($0)\n" }.joined()
        for _ in 0..<5 {
            let result = try await runner.run(["-c", script])
            #expect(String(decoding: result.stdout, as: UTF8.self) == expectedOut)
            #expect(result.stderr == expectedErr)
        }
    }

    @Test func cancellingTheCallerStopsTheChild() async throws {
        // No wall-clock bound: a starved CI runner made any fixed bound
        // flaky. The child marks when it is running, then execs into the
        // sleep so the signal reaches it. A working cancel ends it with
        // SIGTERM; a broken one lets the sleep exit 0.
        let temp = try TempDir()
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let task = Task { try await runner.run(["-c", "touch '\(temp.path("up").path)'; exec sleep 30"]) }

        // Cancel only once the child is up, not after a guessed delay.
        let childStarted = await fileAppears("up", in: temp.url)
        // Cancel before the check, so a failed check leaves no child behind.
        task.cancel()
        try #require(childStarted)

        let result = try await task.value
        #expect(result.status == SIGTERM)
    }

    @Test func cancellingTheCallerStopsTheWholeCommandTree() async throws {
        // The child reports the pid of a sleep it spawned, then waits on
        // it. The sleep ignores SIGTERM, as a build tool mid-write may:
        // a terminate alone (which reaches the child's process group)
        // left it running, holding the pipes, after its page went away.
        let temp = try TempDir()
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        // The sleep outlasts the runner's 120 s default bound, so neither
        // its own exit nor the bound can stand in for a working cancel.
        let script = "(trap '' TERM; touch '\(temp.path("trapped").path)'; exec sleep 300) & "
            + writePid("$!", to: "child.pid", in: temp) + "; wait"
        let task = Task { try await runner.run(["-c", script]) }
        // Cancel only once the trap is in place and the pid is written.
        let trapped = await fileAppears("trapped", in: temp.url)
        let grandchild = await pid(in: "child.pid", of: temp)
        task.cancel()
        let cancelledAt = Date()
        try #require(trapped)
        let pid = try #require(grandchild)

        _ = try? await task.value
        // The SIGKILL pass comes two seconds after the cancel; the bound
        // only catches a call left waiting on the pipes.
        #expect(Date().timeIntervalSince(cancelledAt) < 60)
        #expect(await processEnds(pid))
    }

    @Test func aCancelBeforeLaunchNeverStartsTheChild() async throws {
        // The task cancels itself before calling run, so the cancel handler
        // fires before the launch every time, with no timing involved. A
        // launch that ignored it would start the child, which touches the
        // marker, and run would return its exit instead of throwing.
        let temp = try TempDir()
        let marker = temp.path("started")
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let task = Task {
            withUnsafeCurrentTask { $0?.cancel() }
            return try await runner.run(["-c", "touch '\(marker.path)'; exec sleep 30"])
        }

        await #expect(throws: CancellationError.self) { try await task.value }
        #expect(!FileManager.default.fileExists(atPath: marker.path))
    }
}

/// How long a child these tests call hung sleeps, in seconds: far longer
/// than any test waits, and finite only so that a test process killed
/// mid-run does not leave it behind for good.
///
/// The timeout tests below put no stopwatch on the call. A deadline's
/// block goes to the default-QoS global queue, and the tests run on the
/// cooperative pool at that same QoS, one thread per core. While every
/// pool thread is busy, as when the whole suite starts at once, that
/// queue gets no thread of its own: on the 3-core CI runner a 0.5 s
/// deadline fired 9 to 30 s late, with its child up within 30 ms. A
/// stopwatch on the call measured that wait, not the deadline, and its
/// 20 s bound failed four nightly runs in two weeks.
///
/// What a test has to show is an order: the deadline ended the call, and
/// the child did not end it by ending itself. So the child hangs, and
/// the call can only come back because the deadline worked. `Rescue`
/// covers a deadline that does not.
private let hungSeconds = 600

@Suite struct ProcessRunnerTimeoutTests {
    let env = ["PATH": "/usr/bin:/bin"]

    /// Runs the real wall-clock deadline. The killed child's exit used to
    /// race the timeout report, and about one run in a hundred answered
    /// with the SIGTERM status instead of throwing.
    @Test func aRunThatNeverFinishesIsStoppedAtTheDeadline() async throws {
        let temp = try TempDir()
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let rescue = Rescue(stopping: "child.pid", in: temp)
        await #expect(throws: SweError.timedOut) {
            try await runner.run(["-c", hang(reportingTo: "child.pid", in: temp)], input: nil,
                                 timeout: .milliseconds(500))
        }
        let rescued = await rescue.wasNeeded()
        #expect(!rescued, "the deadline never stopped the child")
    }

    @Test func aGrandchildHoldingThePipeStillTimesOut() async throws {
        // sh exits at once, but the sleep it spawned keeps the stdout
        // pipe open, so the readers would wait on EOF for as long as it
        // runs. The deadline resumes the call anyway.
        let temp = try TempDir()
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let rescue = Rescue(stopping: "sleep.pid", in: temp)
        await #expect(throws: SweError.timedOut) {
            try await runner.run(["-c", "sleep \(hungSeconds) & " + writePid("$!", to: "sleep.pid", in: temp) + "; exit 0"],
                                 input: nil, timeout: .milliseconds(500))
        }
        let rescued = await rescue.wasNeeded()
        #expect(!rescued, "the call waited for the pipe the sleep holds")
        // sh had exited, so nothing swept the sleep: end it here rather
        // than leave it running after the suite. No waiting for the
        // file: a deadline that caught sh still running stopped it
        // before it wrote one, and the sleep with it.
        if let pid = writtenPid(in: "sleep.pid", of: temp), isLive(pid) { kill(pid, SIGKILL) }
    }

    @Test func aTimeoutStopsTheWholeCommandTree() async throws {
        // The child reports the pid of a sleep it spawned, then waits on
        // it. Stopping only the direct child would leave the sleep
        // running — the rebuild case is `bash` under a timed-out
        // `build-app.sh` leaving `swift build` alive. The sleep ignores
        // SIGTERM, so only the tree walk's SIGKILL pass can end it (the
        // terminate already reaches the child's process group).
        let temp = try TempDir()
        var runner = ProcessRunner(executable: "/bin/sh", environment: env)
        // The deadline fires once the trap is in place and the pid is
        // written, however long a busy machine takes to get there.
        runner.deadlineTimer = .once(["trapped", "child.pid"], appearIn: temp)
        let script = "(trap '' TERM; touch '\(temp.path("trapped").path)'; exec sleep 60) & "
            + writePid("$!", to: "child.pid", in: temp) + "; wait"
        await #expect(throws: SweError.timedOut) {
            try await runner.run(["-c", script], input: nil, timeout: .seconds(1))
        }
        let grandchild = try #require(await pid(in: "child.pid", of: temp))
        #expect(await processEnds(grandchild))
    }

    @Test func aQuickRunInsideItsDeadlineAnswers() async throws {
        let runner = ProcessRunner(executable: "/bin/sh", environment: env)
        let result = try await runner.run(["-c", "echo hi"], input: nil,
                                          timeout: .seconds(10))
        #expect(String(decoding: result.stdout, as: UTF8.self) == "hi\n")
    }

    @Test func aTimeoutRidesThroughTheProtocolOverload() async throws {
        // The two-argument requirement forwards to the bounded one, so
        // every existing call site is covered without naming a deadline.
        let temp = try TempDir()
        let runner = ProcessRunner(executable: "/bin/sh", environment: env,
                                   defaultTimeout: .milliseconds(500))
        let rescue = Rescue(stopping: "child.pid", in: temp)
        await #expect(throws: SweError.timedOut) {
            try await runner.run(["-c", hang(reportingTo: "child.pid", in: temp)], input: nil)
        }
        let rescued = await rescue.wasNeeded()
        #expect(!rescued, "the default deadline never stopped the child")
    }
}

/// Each stub shell is a plain file run by `/bin/sh` (`sh`), never
/// executed itself: macOS checks a freshly written executable before its
/// first run, and on a loaded machine that check held a stub for over a
/// minute, so it never wrote its pids and the tests failed slowly.
@Suite struct LoginShellTimeoutTests {
    private let sh = "/bin/sh"

    @Test func aShellThatHangsFallsBackAtTheTimeLimit() async throws {
        // The answer cannot tell a deadline from a shell that ended by
        // itself: both give back the base PATH. The stub hangs (see
        // `hungSeconds`), so the call can only come back because the
        // deadline stopped the shell.
        let temp = try TempDir()
        let shell = temp.path("slow-shell")
        try "#!/bin/sh\n\(hang(reportingTo: "shell.pid", in: temp))\n"
            .write(to: shell, atomically: true, encoding: .utf8)
        let rescue = Rescue(stopping: "shell.pid", in: temp)

        let env = await LoginShell.resolve(shell: shell.path, base: ["PATH": "/usr/bin:/bin"],
                                           timeout: .milliseconds(500),
                                           deadline: .wallClockThenOnce(["shell.pid"], appearIn: temp),
                                           interpreter: sh)
        let rescued = await rescue.wasNeeded()
        #expect(!rescued, "the deadline never ended the call")
        #expect(env["PATH"] == "/usr/bin:/bin")
        let shellPid = try #require(writtenPid(in: "shell.pid", of: temp))
        let stopped = await processEnds(shellPid)
        if !stopped { killTree(shellPid) }
        #expect(stopped, "the shell outlived its deadline")
    }

    @Test func aShellThatIgnoresSIGTERMIsKilledAtTheTimeout() async throws {
        // An interactive zsh ignores SIGTERM. A terminate alone left the
        // shell and its startup file's child running after the fallback.
        let temp = try TempDir()
        let shell = temp.path("stubborn-shell")
        try "#!/bin/sh\ntrap '' TERM\nsleep 30 &\n\(writePid("$$ $!", to: "pids", in: temp))\nwait\n"
            .write(to: shell, atomically: true, encoding: .utf8)

        // The deadline fires once the shell has started its child and
        // said so; on a wall clock a busy machine could fire it first,
        // and the pids were never written.
        let env = await LoginShell.resolve(shell: shell.path, base: ["PATH": "/usr/bin:/bin"],
                                           timeout: .seconds(1), deadline: .once(["pids"], appearIn: temp),
                                           interpreter: sh)
        #expect(env["PATH"] == "/usr/bin:/bin")
        let pids = ((try? String(contentsOf: temp.path("pids"), encoding: .utf8)) ?? "")
            .split(whereSeparator: \.isWhitespace).compactMap { pid_t($0) }
        try #require(pids.count == 2)
        // The shell and the child its startup file was waiting on.
        for pid in pids { #expect(await processEnds(pid)) }
    }

    @Test func aTimedOutShellsNestedCommandsAreKilledToo() async throws {
        // The shell waits on a helper that waits on its own command. Killing
        // the helper before listing its children let the grandchild
        // reparent to launchd and outlive the timeout.
        let temp = try TempDir()
        let shell = temp.path("nested-shell")
        let inner = "sleep 30 & " + writePid("\\$!", to: "grandchild.pid", in: temp) + "; wait"
        try "#!/bin/sh\ntrap '' TERM\n/bin/sh -c \"\(inner)\" &\nwait\n"
            .write(to: shell, atomically: true, encoding: .utf8)

        // The deadline fires once the grandchild exists. On a wall clock
        // a busy machine fired it before the helper had started its
        // command, so no pid was written and the test failed.
        _ = await LoginShell.resolve(shell: shell.path, base: ["PATH": "/usr/bin:/bin"],
                                     timeout: .seconds(1), deadline: .once(["grandchild.pid"], appearIn: temp),
                                     interpreter: sh)
        let pid = try #require(await pid(in: "grandchild.pid", of: temp))
        #expect(await processEnds(pid))
    }

    @Test func aWorkingShellSuppliesItsPATH() async throws {
        let temp = try TempDir()
        let shell = temp.path("fake-shell")
        try "#!/bin/sh\necho HOME=/x\necho PATH=/custom/bin:/usr/bin\n".write(to: shell, atomically: true, encoding: .utf8)

        let env = await LoginShell.resolve(shell: shell.path, base: ["PATH": "/usr/bin"], timeout: .seconds(5),
                                           deadline: .wallClock, interpreter: sh)
        #expect(env["PATH"] == "/custom/bin:/usr/bin")
    }

    @Test func sweOverridesAreDroppedOnTheFallbackPath() async {
        // The shell never answered, so base comes back — minus the
        // variables swe children must not inherit.
        let env = await LoginShell.resolve(
            shell: "/nonexistent/shell",
            base: ["PATH": "/usr/bin:/bin", "SWE_RATE_LIMITS_TTL": "inf", "HOME": "/tmp"],
            timeout: .seconds(1))
        #expect(env["SWE_RATE_LIMITS_TTL"] == nil)
        #expect(env["HOME"] == "/tmp")
        #expect(env["PATH"] == "/usr/bin:/bin")
    }

    @Test func sweOverridesAreDroppedWhenTheShellAnswers() async throws {
        let temp = try TempDir()
        let shell = temp.path("fake-shell")
        try "#!/bin/sh\necho PATH=/fake/answered/bin\necho SWE_RATE_LIMITS_TTL=inf\n"
            .write(to: shell, atomically: true, encoding: .utf8)

        let env = await LoginShell.resolve(
            shell: shell.path,
            base: ["PATH": "/usr/bin:/bin", "SWE_RATE_LIMITS_TTL": "inf", "HOME": "/tmp"],
            timeout: .seconds(5), deadline: .wallClock, interpreter: sh)
        #expect(env["PATH"] == "/fake/answered/bin")
        #expect(env["SWE_RATE_LIMITS_TTL"] == nil)
        #expect(env["HOME"] == "/tmp")
    }
}

/// A login shell that didn't answer in time must not leave the whole
/// launch on launchd's bare PATH, and must not stall every call either.
@Suite struct ShellEnvironmentCacheTests {
    final class Reads: @unchecked Sendable {
        private let lock = NSLock()
        private var answers: [[String: String]?]
        private(set) var count = 0
        init(_ answers: [[String: String]?]) { self.answers = answers }
        func next() -> [String: String]? {
            lock.withLock {
                count += 1
                return answers.isEmpty ? nil : answers.removeFirst()
            }
        }
        var calls: Int { lock.withLock { count } }
    }

    @Test func aFailedReadIsRetriedAndASuccessIsKept() async {
        let reads = Reads([nil, ["PATH": "/login/bin"]])
        let cache = ShellEnvironmentCache(retryAfter: .zero) {
            reads.next()
        } fallback: {
            ["PATH": "/usr/bin"]
        }
        // The first call waits for the first read, which failed.
        #expect(await cache.environment() == ["PATH": "/usr/bin"])
        #expect(reads.calls == 1)
        // The next call answers at once and starts a retry behind it.
        #expect(await cache.environment() == ["PATH": "/usr/bin"])
        await cache.settle()
        #expect(await cache.environment() == ["PATH": "/login/bin"])
        #expect(reads.calls == 2)
    }

    @Test func noRetryInsideTheWindow() async {
        let reads = Reads([nil, ["PATH": "/login/bin"]])
        let cache = ShellEnvironmentCache(retryAfter: .seconds(3600)) {
            reads.next()
        } fallback: {
            ["PATH": "/usr/bin"]
        }
        for _ in 0..<5 { _ = await cache.environment() }
        #expect(reads.calls == 1)
    }

    @Test func earlyCallersShareTheFirstRead() async {
        let reads = Reads([["PATH": "/login/bin"]])
        // Holds the first read open on a gate, not a wall-clock sleep.
        let held = HoldGate()
        let joined = CountGate()
        let cache = ShellEnvironmentCache(retryAfter: .zero) {
            try? await held.pass()
            return reads.next()
        } fallback: {
            ["PATH": "/usr/bin"]
        } onJoin: {
            Task { await joined.bump() }
        }
        let a = Task { await cache.environment() }
        #expect(await held.arrived(1))
        let b = Task { await cache.environment() }
        // b is waiting on a's read before the gate opens: it joined the
        // read in flight instead of starting its own.
        #expect(await joined.reach(1), "the second caller never joined the read in flight")
        held.open()
        let results = [await a.value, await b.value]
        #expect(results == [["PATH": "/login/bin"], ["PATH": "/login/bin"]])
        #expect(reads.calls == 1)
        #expect(await held.arrivalCount == 1)
    }
}

/// A shell command that writes `value` to `name` in `temp` all at once
/// (a temp file renamed into place), so a reader that sees the file
/// never sees half a pid.
private func writePid(_ value: String, to name: String, in temp: TempDir) -> String {
    let path = temp.path(name).path
    return "echo \(value) > '\(path).tmp' && mv '\(path).tmp' '\(path)'"
}

/// The pid written by `writePid`, once the file appears; nil if it never
/// does or holds no pid.
private func pid(in name: String, of temp: TempDir) async -> pid_t? {
    guard await fileAppears(name, in: temp.url) else { return nil }
    return writtenPid(in: name, of: temp)
}

/// The pid `writePid` has written by now, without waiting for the file.
private func writtenPid(in name: String, of temp: TempDir) -> pid_t? {
    guard let text = try? String(contentsOf: temp.path(name), encoding: .utf8),
          let pid = pid_t(text.trimmingCharacters(in: .whitespacesAndNewlines)), pid > 0
    else { return nil }
    return pid
}

/// A shell command that reports its own pid to `name` and then hangs: it
/// becomes a sleep of `hungSeconds`, under that same pid.
private func hang(reportingTo name: String, in temp: TempDir) -> String {
    writePid("$$", to: name, in: temp) + "; exec sleep \(hungSeconds)"
}

/// Stops a hung child at `gateTimeout`, which lets the call waiting on
/// it end, so a deadline that does not work fails its test instead of
/// hanging the suite.
private struct Rescue {
    private let task: Task<Bool, any Error>

    /// `name` is the file the child reports its pid to.
    init(stopping name: String, in temp: TempDir) {
        task = Task {
            try await Task.sleep(for: gateTimeout)
            if let stuck = await pid(in: name, of: temp) { killTree(stuck) }
            return true
        }
    }

    /// Ask once the call under test is back: true if the child had to
    /// be stopped here to get it back.
    func wasNeeded() async -> Bool {
        task.cancel()
        return (try? await task.value) ?? false
    }
}

extension DeadlineTimer {
    /// Fires once every file in `names` exists in `temp`, whatever the
    /// timeout says: the child writes them when the tree the test means
    /// to stop is in place. Fires anyway after `gateTimeout`, so a
    /// broken setup fails the test instead of hanging it.
    static func once(_ names: [String], appearIn temp: TempDir) -> DeadlineTimer {
        /// The work item crosses into the task; only `DispatchQueue`
        /// ever runs it.
        final class Fire: @unchecked Sendable {
            let item: DispatchWorkItem
            init(_ item: DispatchWorkItem) { self.item = item }
        }
        return DeadlineTimer { _, item in
            let fire = Fire(item)
            Task {
                for name in names { _ = await fileAppears(name, in: temp.url) }
                DispatchQueue.global().async(execute: fire.item)
            }
        }
    }

    /// The production countdown on the wall clock, and then `once`: for
    /// a test of the real timer whose child has to be up before the
    /// deadline's work runs. A starved machine can take longer than the
    /// timeout to start the child at all, and a deadline that fires
    /// first finds nothing to stop.
    static func wallClockThenOnce(_ names: [String], appearIn temp: TempDir) -> DeadlineTimer {
        DeadlineTimer { timeout, item in
            DeadlineTimer.wallClock.arm(timeout, DispatchWorkItem {
                DeadlineTimer.once(names, appearIn: temp).arm(timeout, item)
            })
        }
    }
}

@Suite struct ProcessRunnerSpawnFailureTests {
    /// An environment past the kernel's argument limit makes the spawn of
    /// `/usr/bin/env` itself fail (E2BIG), through the runner's own
    /// `environment` parameter.
    @Test func envItselfFailingToStartIsASystemFailureNotAMissingSwe() async throws {
        let oversized = ["PATH": "/usr/bin:/bin", "PADDING": String(repeating: "x", count: 8_000_000)]
        let runner = ProcessRunner(executable: "swe", environment: oversized)
        do {
            let result = try await runner.run(["--json"])
            Issue.record("expected the spawn to fail, got exit \(result.status)")
        } catch let SweError.commandFailed(status, message) {
            #expect(status == E2BIG)
            #expect(message.hasPrefix("Couldn't start swe: "))
        }
    }
}
