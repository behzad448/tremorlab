import XCTest

/// Runs the app on simulated sensors the way it is used, and leaves screenshots.
/// TEST_RUNNER_SHOTS=<folder> writes them as files.
final class WalkThrough: XCTestCase {
    private var app: XCUIApplication!

    override func setUp() {
        continueAfterFailure = false
        app = XCUIApplication()
    }

    private func launch(_ scenario: String) {
        XCUIDevice.shared.orientation = .landscapeLeft
        app.launchArguments = ["-scenario", scenario, "-patient", "DEMO"]
        app.launch()
    }

    private func tap(_ name: String, within: Double = 10) {
        let b = app.buttons[name].firstMatch
        XCTAssertTrue(b.waitForExistence(timeout: within), name)
        let ready = expectation(for: NSPredicate(format: "enabled == true"), evaluatedWith: b)
        wait(for: [ready], timeout: within)
        b.tap()
    }

    private func shot(_ name: String) throws {
        let s = XCUIScreen.main.screenshot()
        let a = XCTAttachment(screenshot: s)
        a.name = name
        a.lifetime = .keepAlways
        add(a)
        if let dir = ProcessInfo.processInfo.environment["SHOTS"] {
            try s.pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }

    /// Wait until the trial is over: the start button is back.
    private func trial() {
        tap("core-trial")
        XCTAssertTrue(app.buttons["Stop trial"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["core-trial"].waitForExistence(timeout: 40))
    }

    private func text(_ part: String) -> XCUIElement {
        app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", part)).firstMatch
    }

    func testIntraoperativeSession() throws {
        launch("intraop_pd")
        sleep(6)
        try shot("1-sensors")
        tap("Intraop DBS")
        tap("Parkinson disease")
        tap("Right")
        try shot("2-intraop-setup")
        tap("start")
        trial()
        tap("stage")
        tap("Lead in, stim off")
        trial()
        for i in 1...4 {
            tap("Amplitude up")
            tap("Amplitude up")
            if i == 2 {
                tap("core-trial")
                sleep(9)
                try shot("3-intraop-trial")
                XCTAssertTrue(app.buttons["core-trial"].waitForExistence(timeout: 40))
            } else {
                trial()
            }
        }
        XCTAssertTrue(text("4 mA").exists)
        tap("Dysarthria")
        XCTAssertTrue(text("side effect from 4 mA").waitForExistence(timeout: 5))
        sleep(1)
        try shot("4-intraop-dose")

        XCUIDevice.shared.orientation = .portrait
        sleep(2)
        try shot("5-intraop-portrait")
        XCUIDevice.shared.orientation = .landscapeLeft
        sleep(1)

        tap("settings")
        XCTAssertTrue(app.buttons["Save"].waitForExistence(timeout: 5))
        try shot("6-settings")
        tap("Cancel")
        tap("Stimulation is off: start washout")
        XCTAssertTrue(text("Washout").waitForExistence(timeout: 5))
        tap("Reject T006")
        tap("Restore T006")
        app.scrollViews.firstMatch.swipeUp()
        tap("Stop session")
        tap("Stop and save")
        tap("Sessions")
        tap("Report", within: 30)
        // the web view starts slowly on a busy machine; an empty page fails
        XCTAssertTrue(app.webViews.staticTexts.firstMatch.waitForExistence(timeout: 60))
        sleep(2)
        try shot("7-report")
        tap("Done")
        tap("Share data")
        sleep(5)
        try shot("8-share")
    }

    func testTimedProtocol() throws {
        launch("finger_tapping")
        tap("Record")
        let tapping = app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Tapping'")).firstMatch
        XCTAssertTrue(tapping.waitForExistence(timeout: 10))
        tapping.tap()
        sleep(3)
        try shot("9-record-setup")
        tap("start")
        sleep(6)
        tap("Marker")
        try shot("10-record-task")
        tap("Repeat task")  // the first run is rejected and done again
        XCTAssertTrue(app.buttons["Finish session"].waitForExistence(timeout: 50))
        XCTAssertTrue(text("decrement").exists)
        try shot("11-record-done")
        tap("Finish session")
        XCTAssertTrue(app.buttons["Report"].waitForExistence(timeout: 30))
        try shot("12-record-finished")
    }
}
