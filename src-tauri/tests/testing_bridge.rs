//! The testing window's real command line, request file and report, against the bridge of this checkout: what is
//! proven is that the desktop and the bridge still agree, which is what a rename on either side breaks and no
//! mocked test on one side notices. No model and no key. On a machine that has the built computer-use driver this
//! opens a real browser and lets it fail to reach a host that does not exist; without the driver it fails earlier.
//! Either way the checks are on what the desktop parses, so it answers the same in both.
//!
//!   OPENSKYDIVE_TEST_PYTHON=bridge/.venv/bin/python cargo test --test testing_bridge -- --ignored

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use openskydive_lib::backend::Invocation;

/// The bridge of this checkout: the app runs this one until it is installed elsewhere.
fn bridge() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../bridge")
}

/// Runs the bridge with the arguments the desktop built, and gives back its exit code and its stdout.
fn run(args: &[String], cwd: &Path) -> (i32, String) {
    let python = std::env::var_os("OPENSKYDIVE_TEST_PYTHON")
        .expect("Set OPENSKYDIVE_TEST_PYTHON to a Python that has the bridge's packages");
    let out = Command::new(python)
        .args(args)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .expect("the bridge interpreter could not be started");
    (out.status.code().unwrap_or(-1), String::from_utf8_lossy(&out.stdout).to_string())
}

/// The runner answers one JSON object on its last line, which is what the desktop shows when a session fails.
fn answer(stdout: &str) -> serde_json::Value {
    let last = stdout.trim().lines().last().unwrap_or("");
    serde_json::from_str(last).unwrap_or_else(|error| panic!("the runner's last line is not JSON ({error}): {last}"))
}

#[test]
#[ignore = "requires the bridge packages in OPENSKYDIVE_TEST_PYTHON"]
fn the_session_command_line_the_desktop_builds_reaches_the_real_runner() {
    let dir = tempfile::tempdir().unwrap();
    let request = dir.path().join("request.json");
    let queue = dir.path().join("queue");
    // What the testing window writes for a Run with nothing in the case editor.
    std::fs::write(&request, serde_json::json!({ "run_id": "smoke-empty", "casesYaml": "", "session": { "mode": "cases" } }).to_string())
        .unwrap();

    let invocation = Invocation::testing_runner(&bridge(), &request, &queue, cfg!(windows));
    // A renamed module, subcommand or flag fails here, not only when a person presses Run.
    assert_eq!(invocation.args, ["-m", "openskydive_bridge.testing", "run", "--request", &request.display().to_string(), "--queue", &queue.display().to_string()]);
    assert_eq!(invocation.cwd, bridge());

    let (code, stdout) = run(&invocation.args, &invocation.cwd);
    let said = answer(&stdout);
    assert_eq!((code, said["ok"].as_bool()), (1, Some(false)), "{stdout}");
    assert!(said["error"].as_str().is_some_and(|text| text.contains("at least one valid test case")), "{said}");
}

#[test]
#[ignore = "requires the bridge packages in OPENSKYDIVE_TEST_PYTHON"]
fn the_case_the_editor_writes_is_understood_and_the_answer_is_the_shape_the_desktop_reads() {
    let dir = tempfile::tempdir().unwrap();
    let request = dir.path().join("request.json");
    let queue = dir.path().join("queue");
    // A case in the shape `serializeCaseYaml` writes, with the fields the newer editor adds. Nothing here is
    // reachable, so the session ends failed; what matters is that the bridge read the case at all.
    let cases_yaml = concat!(
        "cases:\n",
        "  - id: sign-in\n",
        "    name: Sign in\n",
        "    baseUrl: https://app.test\n",
        "    steps:\n",
        "      - id: go\n",
        "        action: goto\n",
        "        url: https://app.test/login\n",
        "      - id: in\n",
        "        action: ai\n",
        "        instruction: Sign in\n",
        "        retries: 1\n",
        "        learned:\n",
        "          target: { selector: '#login' }\n",
        "      - id: ok\n",
        "        action: assert\n",
        "        checks:\n",
        "          - url: { contains: /account }\n",
    );
    std::fs::write(
        &request,
        serde_json::json!({
            "run_id": "smoke-case",
            "casesYaml": cases_yaml,
            "session": { "mode": "cases", "browser": "chrome", "profile": "fresh", "baseUrl": "https://app.test" },
        })
        .to_string(),
    )
    .unwrap();

    let invocation = Invocation::testing_runner(&bridge(), &request, &queue, cfg!(windows));
    let (code, stdout) = run(&invocation.args, &invocation.cwd);
    let said = answer(&stdout);
    // `app.test` resolves nowhere, so the run ends failed whether or not this machine can open a browser: what is
    // checked is that the answer the desktop parses has the shape it reads, not which step got there first.
    assert_eq!(code, 1, "{stdout}");
    for field in ["ok", "status", "summary", "report", "report_path", "run_id"] {
        assert!(said.get(field).is_some(), "the answer has no {field}: {said}");
    }
    assert_eq!(said["ok"].as_bool(), Some(true), "the session ran, so it is not an error: {said}");
    assert_eq!(said["status"].as_str(), Some("failed"), "{said}");
    // The case was understood: the complaint is about the browser or the page, never about the file's shape.
    let text = format!("{said}");
    for wrong in ["unknown field", "needs target", "only allowed", "unknown action", "valid test case", "BOM"] {
        assert!(!text.contains(wrong), "the bridge rejected the editor's case: {text}");
    }
    // Opening the browser counts as part of the run, so the attempt is queued like a mid-step failure, with the
    // fields the testing window's report view reads.
    let saved = queue.join("smoke-case").join("report.json");
    let bytes = std::fs::read(&saved).unwrap_or_else(|error| panic!("{}: {error}", saved.display()));
    let report: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(report["status"].as_str(), Some("failed"), "{report}");
    for field in ["run_id", "mode", "target", "started_at", "ended_at", "usage", "coverage", "element_coverage", "cases", "steps", "artifacts"] {
        assert!(report.get(field).is_some(), "the report has no {field}: {report}");
    }
    assert_eq!(report["client_version"].as_str(), Some(""), "the runner invented a desktop version nobody sent");
}
