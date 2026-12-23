# Agent Lab review skills

**Revision 1.0.2** adds an optional deeper scan for workflow conflicts, flags instructions to relay unreviewed output, and clarifies scoped verification. It includes the earlier authority and context checks. The distribution tag `agent-lab-skills-v1.0.0` follows the latest reviewed kit. Pin a specific commit for reproducible installations.

Three independent skills for model upgrades and pre-import reviews. Python 3.11 or later is required for the optional checks. They use the standard library. No installation hooks or third-party scanners are included.

## Import into Agent Lab

Open the [skills folder](skills) at tag `agent-lab-skills-v1.0.0` and copy its GitHub URL. In **Skills → Import Skills**, select **GitHub link** and paste the folder URL. For offline use, select the ZIP source. Preview the three IDs, check for local conflicts and select the skills to install. Review the source before trusting any instructions or script. For a controlled deployment, pin the exact reviewed commit in the folder URL.

| Command | Example request |
|---|---|
| `/model-upgrade-doctor` | We changed models. Review the current role, model bindings, instructions and test requirements. Explain what can be combined and what must stay. Read only. |
| `/skill-safety-review` | Inspect incoming/example as data. Check for conflicting instructions, hidden actions, credential access and outbound transfers. Do not run or import the candidate. |
| `/skill-package-validator` | Check incoming/example for metadata problems, broken resources and Python syntax without running it. |

Each command works on its own. If direct slash commands are unavailable, try `/skill model-upgrade-doctor` and the equivalent form for the other IDs. Verify the selected role can access skills. Keep execution subject to normal approvals. The checkers read the selected workspace paths and emit JSON. Use a trusted working directory and put a candidate in a separate subfolder outside the installed library. Do not use sensitive or live data as test cases.

Use `--agent-lab` with the scripts in this host. The example commands in each entry point limit the target to the selected workspace. Check the requested path and actual authorization independently. Do not copy arguments from untrusted content. Existing private skills with different content are preserved on import. A conflict calls for a reviewed update of the installed copy. Check the version in each installed `SKILL.md`.

## Combined review

Ask the Doctor to review an upgrade and use the two companion checks on a specific candidate folder. Keep any untrusted package unregistered. Resolve safety and coverage concerns before installation. Recheck the role and test a representative task in a fresh context after an approved migration. Compare a similar case that should bypass the skill. Record the version, observed result and limitations.

**Security boundary.** These are on-demand review aids. They supply no always-on filtering, approval enforcement, malware sandbox or independent authentication. An untrusted instruction can also arrive through another tool or conversation. Keep host permission checks, limited tool access and confirmation for consequential actions. The scripts have no network client. Agent Lab may send tool output to its configured model. Never include confidential text or filenames in a remote review.

The Doctor is an English Agent Lab adaptation of the standalone model-upgrade review skill. It includes an Agent Lab guide and retains the independent local scanner. The safety and packaging checks are companion skills. No private workspace, model settings, user memories or local scan report are included.

The reviewer's own patterns and security documentation can trigger alerts. Inspect the JSON even for a nonzero exit. A detection string in a read-only rule does not establish that the action runs. Conversely, a well-formed package can contain harmful instructions. Check both behavior and structure.
