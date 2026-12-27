# Security Policy

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues, discussions, or pull requests.**

Instead, please report them privately using GitHub's **Private Vulnerability Reporting**:
1. Go to the [**Security** tab](https://github.com/yukido0205/cross-platform-qc/security/advisories/new) of this repository.
2. Click **"Report a vulnerability"** and include reproduction steps, affected files/scripts (e.g., `.agents/hooks/pre-tool-guard.py`, `run_suite.py`), and potential impact.

You can expect an initial response acknowledging your report as soon as practical, followed by status updates as a fix is prepared and verified.

## Security Model & Scope

`cross-platform-qc` runs locally inside a tester's or developer's machine and AI coding assistant session:
- **Zero telemetry / external network calls:** All hooks and runners operate strictly on local inputs, `adb`, `xcrun simctl`, and Maestro CLI/MCP streams.
- **Defense-in-depth hooks:** `.agents/hooks/pre-tool-guard.py` acts as a local guardrail enforcing workspace containment and black-box discipline, not as an untrusted-code sandbox boundary. Always review third-party pull requests and untrusted Maestro YAML flows before executing them locally.
