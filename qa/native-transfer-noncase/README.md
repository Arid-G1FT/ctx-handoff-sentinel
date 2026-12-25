# Public noncase stock-host regression (test-only proposal)

This is a **separate ordinary CI regression** on an explicitly reviewed same-repository
PR branch named `test/ctx-native-public-noncase-…`. It does not create, modify,
trigger or satisfy the independently protected native IPC canary. No formal LWF case,
human identity, actual model inference, billing, release, permission grant, or work order
is tested. Both frozen public product sides are built from exact b2385e69.
No test is currently running on a hosted runner: **NOT_RUN**.

The existing CI only tests components and direct entry points. This test reuses the
previously reviewed V3 generic synthetic timetable fixture, exact native.py,
proof.py, dsh-peer.mjs, peer-proof.mjs and package lock unchanged. The copied
acquisition stage.py alone rejects every redirect before following and disables
ambient proxies; the original reviewed protected kit is not modified. Offline
acquisition controls mock urllib; no external network probe.
The only offline test exclusions/replacement concern the separate protected-workflow
protection/trigger tests, which remain unchanged in their own original kit. New
ordinary-fixture boundary tests are independent. No product source is changed.

Acquisition is separated from runtime. The stock Codex Linux0.172.0-alpha.2 wrapper,
platform tar integrity and the two shipped Linux entrypoint/code-mode-host hashes
are exact. The tagged [npm publisher](https://github.com/openai/codex/blob/rust-v0.172.0-alpha.2/codex-cli/scripts/build_npm_package.py)
explicitly omits the redundant standalone exec-server, while the tagged
[package layout](https://github.com/openai/codex/blob/rust-v0.172.0-alpha.2/scripts/codex_package/layout.py)
and [wrapper](https://github.com/openai/codex/blob/rust-v0.172.0-alpha.2/codex-cli/bin/codex.js)
establish the bin paths. The fixture does not invoke standalone exec-server.
Unexpected binary names/locations, missing entrypoints and changed hashes fail
closed; the full pinned tar SRI retains integrity of other resources. Node24.24.0,
DSH0.2.2-rc.5 and 741 integrity-pinned public dependency entries are exact.
Python3.12.16 is supplied by pinned official setup-python. No npm install scripts,
provider credentials, Git persistence, user data, private branches or sealed examples.
The workflow token has only contents read permission. It uploads one bounded
count/digest receipt, not logs, original inputs, config, profiles, or database.
The test branch and its exact PR SHA must be reviewed before creation/PR; normal
CI on existing branches is unaffected. A new push may run the existing normal CI jobs.

On a stock Ubuntu22.04 GitHub hosted runner, the new process must obtain a **new
unprivileged same-UID** user/mount/network/PID namespace using standard util-linux.
Only within it, initialize its sole loopback and private sysfs/run/tmp mounts;
all namespace-scoped capabilities are dropped before the actual fixture, with
no-new-privileges, clean environment, UID equality, distinct network/mount namespaces,
actual interface list and sysfs verified. There is no sudo, host AppArmor/sysctl change,
setuid elevation, credential forwarding, Docker socket, host-network fallback or
sandbox relaxation. Unsupported namespace, IPC, pinned package, sandbox, hook,
provider shape or resource limit fails before inference or produces INCOMPLETE,
never PASS by skipping. No host policy or security profile is changed. The runner
image and actual support remain **unverified** until the ordinary reviewed run.

Proof: both directions require genuine stock Codex root/turn/userPromptSubmit/
hook-completed source and same native hookPrompt fragment in actual local scripted
Responses input, plus genuine stock DSH root command/run+done, current user/model
event and same-source stream input. Both use fresh isolated synthetic root
sessions, source-selection and scoped receipt; reject read before offer/accept
and accept before preview; exact reference version/source/authority none,
source update and revoke followed by actual fresh Continue with no newly exposed
selected text/ref in any role/metadata. Prior accepted history is not claimed erased.
Strict V3 validators and false-positive controls remain unchanged.
Stock runner support and binary archive parity have not yet been executed.
A future PASS_PUBLIC_NONCASE is an ordinary synthetic regression, not the
independently protected V3 canary, native compaction+handoff, cross-device,
provider reasoning, user identity, real effectiveness, or LWF acceptance.

The bounded result validator independently requires frozen operation counts:
Codex→DSH six actual native Codex operations/local scripted requests and sixteen
DSH operations; DSH→Codex fifteen actual Codex operations/local requests and six
DSH operations. In PASS all three fresh receiver wire and owner digests must be
distinct; remote call count must be integer zero, not Boolean. Incomplete route
checks must be the exact observed prefix and unknown exception text is not
forwarded. All offline controls run with env-i, empty HOME before acquisition.
