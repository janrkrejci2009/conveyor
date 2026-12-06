# Bug cards

A bug card adds two steps before the tracer bullets in `implement`: a feedback loop, and a cause.

## 1. Build a feedback loop that goes red

A **feedback loop** is one command that fails on this bug and passes when the bug is fixed. Build the loop before you form a theory about the cause.

Try these in order, and stop at the first that reaches the bug:

1. A failing test at a seam.
2. A script that calls the running program: an HTTP request, or a command with a fixture input compared against a known-good output.
3. A captured request, payload, or event log replayed through the code path.
4. A small harness that calls the faulty code path directly, with its dependencies replaced.
5. A loop of many random inputs, for a bug that shows up only sometimes.
6. `git bisect run` with a check command, for a bug that appeared between two known commits.

Then tighten the loop. Pin the time, seed the random generator, and isolate the filesystem, so that the loop gives the same verdict on every run. Narrow the setup so that the loop finishes in seconds.

For a bug that shows up only sometimes, raise the reproduction rate: repeat the trigger, add load, narrow the timing window.

This step is done when you have run one command that:

- drives the faulty code path and asserts the exact symptom from the brief,
- gives the same verdict on every run,
- finishes in seconds,
- runs with no human.

If you cannot build such a loop, block the card. List what you tried and what you would need: access to an environment, a captured artifact, or permission to add temporary instrumentation.

## 2. Find the cause

List the candidate causes. On each pass, pick the check that rules out the most candidates, get runtime evidence, and eliminate. When the program's state is unclear, add logging and read the logs as the code runs.

This step is done when one cause explains the symptom and the evidence rules out the others.

## 3. Fix and prove

1. Commit the failing loop first, as a test where that is cheap.
2. Write the smallest change the evidence justifies. Leave out any change that "might also help".
3. Run the loop. It passes.
4. When evidence refutes a theory, undo what the theory motivated.

Put the lines that show the loop's failing verdict and its passing verdict into your handoff summary. Remove credentials and personal data from those lines first. Then continue with step 4 of `implement`.
