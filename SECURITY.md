# Security policy

DebugLens Edge is a security-relevant tool, and we take vulnerabilities in it
seriously. Thank you for helping keep its users safe.

## Supported versions

The project is pre-release (0.x). Security fixes are made on the default
branch only; there are no maintained release branches yet.

| Version                    | Supported |
| -------------------------- | --------- |
| Default branch (0.1.x dev) | Yes       |
| Anything else              | No        |

## Reporting a vulnerability

**Do not report security vulnerabilities through public issues, discussions,
or pull requests.**

Report them privately through GitHub's private vulnerability reporting:

1. Open the repository's **Security** tab.
2. Select **Report a vulnerability**.
3. Fill in the advisory form with the details listed below.

This creates a draft security advisory that only you and the maintainers can
see. See GitHub's guide to
[privately reporting a security vulnerability](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability).

If the **Report a vulnerability** button is not available, private reporting
has not been enabled yet. In that case, open a public issue that only asks the
maintainers to provide a private reporting channel, **without any details about
the vulnerability**, and wait for a response.

### What to include

- The affected component (SDK, API, MQTT bridge, simulator, dashboard,
  container images, CI configuration) and version or commit.
- A description of the issue and its impact.
- Steps to reproduce, ideally a minimal proof of concept.
- Any known mitigations or workarounds.

### What to expect

The project is maintained by volunteers, so the timelines below are goals, not
guarantees:

- Acknowledgement of your report within 7 days.
- An initial assessment within 14 days.
- Coordinated disclosure: we agree on a disclosure date with you, publish a
  GitHub security advisory with the fix, and credit you unless you prefer
  otherwise.

## Scope

In scope: the code, configuration, container images, Compose file, and CI
workflows in this repository.

Out of scope:

- Deployments that ignore the documented guidance, such as exposing the API
  (which has no built-in TLS, and whose operator roles do not limit which
  devices an operator may read) to untrusted networks.
  The missing controls are listed in the
  [security baseline](docs/security/baseline.md).
- Vulnerabilities in third-party dependencies without a demonstrated impact on
  DebugLens Edge (please report those upstream).
- Social engineering, physical attacks, and denial-of-service by volume.

## Safe harbor

We will not pursue legal action against people who, in good faith, research
and report vulnerabilities in line with this policy: test only against your
own installations, avoid accessing or modifying other people's data, avoid
degrading service for others, and give us reasonable time to fix an issue
before disclosing it.

## Security design

The implemented security controls, known gaps, and rules for contributors are
documented in the [security baseline](docs/security/baseline.md). The checks
made before the first release, and the risks accepted then, are recorded in the
[release security review](docs/security/release-review.md).

## Maintainer checklist

Repository administrators should keep these GitHub settings enabled:

- Private vulnerability reporting (Settings, Code security).
- Secret scanning with push protection.
- Dependabot alerts and security updates.
- Code scanning, which receives the CodeQL results of the `Security`
  workflow.
- Branch protection on the default branch, requiring the `CI (Python)`,
  `CI (frontend)`, `CI (end-to-end)`, `CI (containers)`, and `Security`
  workflows to pass.
