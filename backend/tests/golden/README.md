# Golden fixtures: Node's answers, recorded

Sixteen test modules in `backend/tests/` compare a Django port with the Node code it replaced
(`api/`, `server.js`, `src/config`, `src/utils`). Each comparison now has two halves:

- **Fixture half (always runs).** Django's result must equal Node's output as recorded in
  `fixtures/<test module>.json`. The test's current input must also equal the recorded input, so
  a fixture is never applied to different cases.
- **Live half (runs when Node is available).** Node runs as before, and Django must equal it too.
  Live Node must also equal the fixture, so a fixture that no longer matches Node fails loudly.

The tests apply the same equality and the same adjustments to both halves. The helper is
`tests/golden/__init__.py` (`golden.expectations`, `golden.check_exporter`).

## Running without Node

```
cd backend
LOS_GOLDEN_OFFLINE=1 .venv/Scripts/python.exe -m pytest tests/test_pdf_compat.py ...
```

`LOS_GOLDEN_OFFLINE=1` skips every live-Node half. When `node` is not on `PATH`, the same thing
happens automatically. Some checks exist only while Node does, so offline they skip:

- `test_batch_one.py::test_reference_migrator_refuses_non_test_databases_before_connecting`
  checks a guard in a Node tool (`parity/migrate-node.mjs`).
- `test_security_compat.py` tests marked `needs_stack` exchange sessions, KV values and OTP codes
  with a running Node process through a shared Postgres and Redis.

## Re-recording (Node only)

Only re-record when the Node reference changes. Run from the repository root, with Node on
`PATH`. No `.env` file is read:

```
backend/.venv/Scripts/python.exe backend/tests/golden/record.py                    # every module
backend/.venv/Scripts/python.exe backend/tests/golden/record.py test_pdf_compat    # some modules
```

The recorder runs the golden modules under pytest with `LOS_GOLDEN_RECORD=1`. Tests that need a
database are deselected, because none of them calls Node. In record mode, each
`golden.expectations` call runs the test's own Node code path with the test's own input. It
captures only Node's output: the subprocess's stdout, or for the LMS transport, the requests the
stand-in server saw Node send. The captures replace `fixtures/<module>.json`. The tests still
compare Django with that live output during recording, so a failure there is reported, but it
does not change what is written. Review the diff before keeping a re-recording.

Exporter checks (`golden.check_exporter`) capture what an exporter such as
`backend/ai/export-content.mjs` would write. The preload `capture-writes.mjs` intercepts
`fs.writeFileSync`, so nothing on disk changes. The fixture half then compares the checked-in
JSON with those captures, which is what the exporter's own `--check` does.

**Never regenerate a fixture from Django output,** and never edit expected values by hand. A
fixture is the evidence that Django matches Node. If it were written from Django, every Django
bug would pass. If Django and a fixture disagree, fix Django, or record an owner-approved
exception in `backend/docs/coverage/README.md` and apply it in the test, as the existing
exceptions are. After Node is retired, the fixtures are frozen. A deliberate behaviour change
then means changing the test and citing its ledger number, not re-recording.

## What a fixture holds

```
format, module, caseCount
provenance:
  source                          always "node"
  nodeReferenceCommit             git log -1 --format=%H -- api server.js src/config src/utils
  nodeReferenceUncommittedChanges true if those paths had local changes when recorded
  nodeVersion                     node --version
  recordedAt                      UTC time of recording
  recorder                        the command that wrote it
parityExceptions                  adjustments the module's tests make, with ledger numbers
cases: [{id, input, output}]      one line per case
```

Provenance names the Node code the fixture describes. `nodeReferenceCommit` is the last commit
that touched the Node reference paths. If `nodeReferenceUncommittedChanges` is true, the fixture
came from uncommitted Node code and should be re-recorded from a clean tree. The loader refuses a
fixture whose provenance source is not Node.

Case flags:

- `inputDigest`: the input is stored as `{sha256, length}` of its JSON, not in full. The PDF
  signature cases use it because their input embeds `accounts/assets/Icon.png` (108 KB), which the
  test rebuilds from the repository.
- `outputDigests`: parts of Node's output too large to keep are stored as `{sha256, length}`, and
  the test compares Django's value the same way. Only one case uses it:
  `test_pdf_compat:damaged-pngs`, where the icon decodes to 6.4 MB of RGBA hex. The live half
  still compares the full pixels.
- `generatedInput`: the input is generated fresh on every run (pypdf encrypts with a random file
  ID). The fixture half uses the recorded input; the live half uses a fresh one.
- In `test_lms_read_transport`, the stand-in server's port is stored as `<port>`.

Some inputs are built by Node itself: workflow definitions, PDF forms and documents to sign. For
these, the fixture records both the input and the answer, and the fixture half feeds Django the
recorded input. `test_security_compat`'s `python-values` case runs the other way round: the input
is values Python made with fixed salts and IVs, and the output is Node's verdict on them.

`tests/vectors/vectors.json` (used by `test_security_compat.py`) is an older Node fixture written
by `tests/vectors/make_vectors.mjs`. It is not managed by this recorder.
