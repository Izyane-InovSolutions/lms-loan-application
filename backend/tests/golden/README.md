# Golden fixtures: Node's answers, recorded

Twenty-seven test modules in `backend/tests/` compare a Django port with the Node code it replaced
(`api/`, `server.js`, and the frontend's `src/config` and `src/utils`, now `frontend/src/domain/`). The Node backend (`api/`, `server.js`) has been
retired, so most comparisons are now **frozen**: Node's recorded output is the only reference.
The frontend's shared code (`frontend/src/domain`) still exists, so the cases that run it stay
**live**. Each comparison has up to two halves:

- **Fixture half (always runs).** Django's result must equal Node's output as recorded in
  `fixtures/<test module>.json`. The test's current input must also equal the recorded input, so
  a fixture is never applied to different cases.
- **Live half (live cases only, when Node is available).** Node runs the frontend code as before,
  and Django must equal it too. Live Node must also equal the fixture, so a fixture that no longer
  matches Node fails loudly. A frozen case passes `run_node=None` and has no live half.

The tests apply the same equality and the same adjustments to both halves. The helper is
`tests/golden/__init__.py` (`golden.expectations`, `golden.check_exporter`, both of which take a
frozen case: `run_node=None`, `frozen=True`).

## Running without Node

```bash
cd backend
LOS_GOLDEN_OFFLINE=1 .venv/bin/python -m pytest tests/test_pdf_compat.py ...
```

`LOS_GOLDEN_OFFLINE=1` skips every live-Node half. When `node` is not on `PATH`, the same thing
happens automatically. Frozen cases are unaffected either way.

## Re-recording (live cases)

Re-record a module when the frontend code its live cases run (`frontend/src/domain`)
changes on purpose. Only the live cases are recorded afresh. Frozen cases
cannot be re-recorded, since their Node code is gone: in record mode each one leaves a marker and is
still checked against its fixture, and the recorder copies it from the committed fixture unchanged,
with the provenance it was recorded with (`frozenFrom`). The recorder writes nothing for a module
that would lose a recorded case (one removed from the tests). Run from the repository root, with
Node on `PATH`. No `.env` file is read:

```bash
backend/.venv/bin/python backend/tests/golden/record.py test_policy_rules    # some modules
```

The recorder runs the named modules under pytest with `LOS_GOLDEN_RECORD=1`. Tests that need a
database are deselected. In record mode, each `golden.expectations` call runs the test's own Node
code path with the test's own input. It captures only Node's output (the subprocess's stdout). The
captures replace `fixtures/<module>.json`. The tests still compare Django with that live output
during recording, so a failure there is reported, but it does not change what is written. Review
the diff before keeping a re-recording.

Exporter checks (`golden.check_exporter`) compare checked-in JSON with what an exporter wrote.
The exporters that read `api/` were retired with Node and their checks are frozen
(`frozen=True`); the ones that read `frontend/src/` still run live, through the preload
`capture-writes.mjs`, which intercepts `fs.writeFileSync` so nothing on disk changes.

**Never regenerate a fixture from Django output,** and never edit expected values by hand. A
fixture is the evidence that Django matches Node. If it were written from Django, every Django
bug would pass. If Django and a fixture disagree, fix Django, or record an owner-approved
exception in `backend/docs/coverage/README.md` and apply it in the test, as the existing
exceptions are. A deliberate behaviour change means changing the test and citing its ledger
number, not re-recording.

## What a fixture holds

```text
format, module, caseCount
provenance:
  source                          always "node"
  nodeReferenceCommit             git log -1 --format=%H -- <nodeReferencePaths>
  nodeReferencePaths              the Node code paths: new recordings name frontend/src/domain;
                                  fixtures recorded earlier name api server.js src/config src/utils
                                  or frontend/src/config frontend/src/utils
  nodeReferenceUncommittedChanges true if those paths had local changes when recorded
  nodeVersion                     node --version
  recordedAt                      UTC time of recording
  recorder                        the command that wrote it
parityExceptions                  adjustments the module's tests make, with ledger numbers
cases: [{id, input, output}]      one line per case; a frozen case carried over by a later
                                  recording also has frozenFrom: the provenance it was recorded with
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
- Placeholders for values that vary per run or must not be stored: the stand-in server's port
  (`<port>` in `test_lms_read_transport`, `127.0.0.1:<port>` in `test_crb_soap`) and the test's
  throwaway signing key (`<private-key>` in `test_ai_cloud_ocr`, whose JWT signatures are stored
  stripped; the test verifies Django's signature with the public key instead).

Some inputs are built by Node itself: workflow definitions, PDF forms and documents to sign. For
these, the fixture records both the input and the answer, and the fixture half feeds Django the
recorded input. `test_security_compat`'s `python-values` case runs the other way round: the input
is values Python made with fixed salts and IVs, and the output is Node's verdict on them.

`fixtures/test_db_schema.json` holds the catalog description (tables, columns, constraints,
indexes, sequences, enum types and Drizzle's tracking rows) of a database migrated by Node's
Drizzle runner; `test_db_schema.py` compares Django-migrated databases with it.

`tests/vectors/vectors.json` (used by `test_security_compat.py`) is an older Node fixture, written
by a Node script retired with the backend. It is frozen too and not managed by this recorder.
