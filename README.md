# hillclimber

A caller-driven, local experiment CLI. You edit and think; hillclimber
measures, records evidence and makes scoped Git decisions. No agent service or
Node runtime. Start with `build/hillclimber --help`: its quickstart is complete
and executable, including one-time setup and a keep/discard cycle. Every
command also has `--help`.

Experimental source preview, tested on macOS arm64. Build prerequisites:
SBCL **2.6.9** on PATH, Git at /usr/bin/git, /bin/sh, and Homebrew zstd.
Python 3 is needed for integration tests. First bootstrap needs network access
for pinned Lisp sources. Linux and other architectures remain unverified.

Build from a checkout:

```sh
git clone https://github.com/lsj5031/hillclimber.git
cd hillclimber
./bootstrap.sh
python3 integration.py
```

`bootstrap.sh` verifies exact source revisions in `.deps/` and builds/tests
with ASDF and SBCL `--no-userinit --no-sysinit`. After dependencies are
present, `sbcl --no-userinit --no-sysinit --non-interactive --load build.lisp`
works offline. The native executable is `build/hillclimber`. Runtime requires
Git and `/bin/sh` plus the macOS image's Homebrew `libzstd.1.dylib`, but no
Lisp initialization or dependency fetch.

Add the checkout's build directory to PATH or invoke the executable by its
absolute path. From the checkout root: export PATH="$PWD/build:$PATH".
The demo requires your usual Git user.name and user.email configuration.

The executable's quickstart (run in a new disposable or dedicated worktree):

```sh
mkdir -p demo/src && cd demo && git init
echo slow > src/value
echo '#!/bin/sh' > bench.sh
echo 'if grep -q fast src/value; then echo METRIC elapsed_ms=5; else echo METRIC elapsed_ms=10; fi' >> bench.sh
echo '#!/bin/sh' > checks.sh
echo 'test -s src/value' >> checks.sh
git add src bench.sh checks.sh && git commit -m 'Set up experiment'
hillclimber init --name Demo --metric elapsed_ms --direction lower --unit ms --scope src --max-runs 12 --benchmark bench.sh --check checks.sh
hillclimber run --baseline --repeat 3
hillclimber begin --hypothesis 'Try fast value'
echo fast > src/value
hillclimber run --repeat 3 --timeout 120
hillclimber decide keep --reason 'Lower median; checks passed'
hillclimber begin --hypothesis 'Try slow again'
echo slow > src/value
hillclimber run
hillclimber decide discard --reason 'Regression'
hillclimber status --context --json
```

The six commands are `init`, `begin`, `run`, `decide`, `status`, `recover`.
`init` requires a clean, committed worktree.
Use `--project PATH` to target an exact worktree root and `--json` for
versioned, machine-readable stdout. Run `status --context --json` to resume.
All tests create disposable repositories under `scratch/`; they do not touch
user Git data. Build products and test fixtures stay ignored in this project.

For dependencies, licenses and verification evidence see `DEPENDENCIES.md`
and `VERIFICATION.md`. Linux is not yet tested; macOS results do not imply
Linux support. Evaluator protection is cooperative, not a sandbox. A shell
script can deliberately write outside scope or detach a descendant; only
ordinary process-group descendants are cleaned up. Journal fsync and tested
process-crash recovery do not guarantee arbitrary power-loss durability.

## Automatic decisions

After `run --baseline`, use `begin` and edit the declared scope as usual.
Then run `hillclimber run --auto --repeat 3 --json` to measure and decide
under one project lock. `--baseline` and `--auto` are mutually exclusive.
Plain `run` still leaves the candidate pending for `decide`.

`run --auto` keeps a changed candidate only if every sample passes and the
median beats the accepted best by more than the configured absolute tolerance.
It discards ties, regressions, improvements at or below tolerance, candidates
without changes, and ordinary measurement failures such as a failed check,
missing metric, or timeout. Discard restores tracked scope paths and backs up
new files in `.auto/recovery/`.

Both resolved decisions exit `0`. The result includes `candidate`, `decision`
(`keep` or `discard`), `head`, `recovery` (path or `null`), `next`, and `score`
(the measured median, or `null` if measurement failed). Precondition and
integrity errors use their existing exit codes. Evaluator exit `126` or `127`
and unexpected evaluator signals are treated as execution errors and exit `5`.
Ctrl-C exits `130` and SIGTERM exits `143`. Errors and cancellation before
decision intent leave edits pending, and started executions consume budget.
After an interrupted measurement, run `recover` and inspect `status`.
Once intent is recorded, `recover` or another `run --auto` finishes that
decision using the journal, with no additional execution budget.

## License and acknowledgments

[MIT](LICENSE). The experiment/measure/keep-or-discard mechanism comes from
[pi-autoresearch](https://github.com/davebcn87/pi-autoresearch), by Tobi Lütke
and David Cortés. Hillclimber adapts that mechanism into a standalone CLI
that any human or agent with shell access can drive. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the upstream MIT notice
and [DEPENDENCIES.md](DEPENDENCIES.md) for dependency licenses.
