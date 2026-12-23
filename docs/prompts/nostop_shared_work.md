# The prompt with --nostop and --shared-work (arm `scalemas`)

Rendered by `scalemas/prompts.py` as `prompt('scalemas', 300, 21600, nostop=True, shared_work=True, agents=4)`
(`--agents 4 --wall 21600`; `--actions` is not used under --nostop): **1588** words.
Words (`len(text.split())`) with the same settings: flags off 1517 (default.md), --nostop 1503, --shared-work
1601, both 1588; arm `nocomm` 1307, with --nostop 1306 (--shared-work needs a communication arm).

Both flags are opt-in and off by default; off, the prompt and the tools are byte-identical to default.md
(`tests/test_nostop_shared.py`). Facts only: no advice on how to split work or coordinate, nothing ProgramBench-specific
beyond the text already there. Every change, before -> after, and what it rests on:

### --nostop (mechanism: `scalemas/mini.py`; as s3's no-stop rule, arXiv 2611.08615)

1. Added after the wall-limit sentence (s3's wording, N = wall / 60):
   `You must keep working for the full 360 minutes, until the deadline; you cannot end your turn or stop before then.`
   Rests on: every request has `tool_choice: "required"`; a response without a function call does not end the agent
   (the next request goes on the same history; backoff 0, 0, 30, 60, 120, 120 ... s from the 3rd in a row);
   mini's step limit is 0 (none) and the action limit is not applied. What can still end an agent: the deadline,
   the shared output-token / dollar budget, a spending cap, a final (non-transient) API error, the context
   window (only without --compact; transient failures are re-sent until the deadline).
2. Removed from `PROTOCOL`: `Finish with a plain final response once your workspace is ready for submission.`
   (a final response does not end the agent any more).
3. Removed from the last paragraph: `Your action limit is 300;` and `Every tool call, including a rejected call,
   consumes an action.` (no action limit); `the run wall limit is 21600 seconds.` becomes the sentence
   `The run wall limit is 21600 seconds.`
4. Agensh's iron rule 1 (ProgramBench text, `NOSTOP_SUBSTITUTIONS`, exact replacement, error if not found): `breaks down work itself, decides itself, and finishes itself. There is no external input;` ->
   `breaks down work itself, and decides itself;` ("finishes itself" / "no external input" contradict the NOSTOP
   sentence).

### --shared-work (mechanism: `run.py`, `scalemas/runtime.py`; as s3's shared workspace)

1. `PROTOCOL`: `All agents solve the same task in independent workspaces. Only published messages cross workspace
   boundaries.` -> `All agents solve the same task in one shared /work.` Rests on: one named Docker volume
   (`scalemas-<tag>-work`) mounted read-write as /work in every agent container, filled once from the image's /work.
2. `PROTOCOL`: removed `You cannot read peers' code directly: publish reusable code in bounded messages.` (false:
   every agent's code is in the shared /work).
3. `PROTOCOL` (only without --nostop, which removes the sentence): `Finish with a plain final response once your
   workspace is ready for submission.` -> `... once /work is ready for submission.`
4. Last paragraph: `Each agent submits its own workspace. Evaluation reports each score and the best of N; there is
   no shared main branch.` -> four `SHARED_FACT_SENTENCES` in s3's wording (N = --agents) and `Evaluation reports the
   score of that one submission.`:
   - `All 4 agents of the team read and write the same /work at the same time: a file one agent writes or deletes there is at once what the others see, and a write can overwrite a teammate's change.` -- one volume, the same UID 10001 in every container; run.py's pre-run self-check: agent k writes a file, agent k+1 reads and removes it, agent k no longer sees it.
   - `/work holds one git repository shared by all agents (one .git: one index, one working tree, one checked-out branch), and git commands run at the same time can fail on its lock (e.g. .git/index.lock).` -- the image's /work is a git repository (one commit on the default branch); the volume holds that one .git; the self-check runs `git -C /work rev-parse --verify HEAD` in every container.
   - `Build outputs and any other files created under /work are shared too; everything outside /work (each agent's container, home directory, processes and files) is its own.` -- only /work is a volume; each agent has its own container (root filesystem, /home/scalemas, /tmp, PID namespace, `--network=none`).
   - `When the run ends, the team submits one repository: the shared /work as it is then.` -- run.py stops every agent container, then packs the volume once (official/shared); score.py scores that one submission. The run ends when every agent has stopped or at the wall deadline.
   - `Evaluation reports the score of that one submission.` -- score.py: `score`, no mean / best-of-N.
5. Tool `shell` description: `Run a shell command in your private /work; 60s timeout.` -> `Run a shell command in the
   shared /work; 60s timeout.` The substrate tools (`publish_message`, `search_datastore`, `visit_messages`) and
   `read_file` are unchanged (read_file reads the shared /work; its resource addresses are content hashes).

Checked and unchanged: the rest of `PROTOCOL` (datastore, citation, limits; "Shared messages survive an agent
finishing or failing" stays true: budgets/caps can still stop an agent), the ProgramBench text (`task_text.task_parts()`:
"the files git would add in your workspace" is the shared /work under --shared-work; not edited). The one exception, under --nostop only: Agensh's iron rule 1 "... decides itself,
and finishes itself. There is no external input" contradicts the NOSTOP sentence and is removed (--nostop item 4 above).

## Diff against the flags-off prompt (lines)

```diff
--- off
+++ on
@@ -3 +3 @@
-independent workspaces. Only published messages cross workspace boundaries.
+one shared /work.
@@ -22,2 +21,0 @@
-You cannot read peers' code directly: publish reusable code in bounded messages.
-Finish with a plain final response once your workspace is ready for submission.
@@ -135 +133 @@
-1. **Fully autonomous**: the whole team defines requirements itself, breaks down work itself, decides itself, and finishes itself. There is no external input;
+1. **Fully autonomous**: the whole team defines requirements itself, breaks down work itself, and decides itself;
@@ -154 +152 @@
-Each agent submits its own workspace. Evaluation reports each score and the best of N; there is no shared main branch. Your action limit is 300; the run wall limit is 21600 seconds. Every tool call, including a rejected call, consumes an action. Use shell for commands (60 seconds maximum each). read_file exposes a file and a content-addressed resource reference. No internet is available inside the workspace.
+All 4 agents of the team read and write the same /work at the same time: a file one agent writes or deletes there is at once what the others see, and a write can overwrite a teammate's change. /work holds one git repository shared by all agents (one .git: one index, one working tree, one checked-out branch), and git commands run at the same time can fail on its lock (e.g. .git/index.lock). Build outputs and any other files created under /work are shared too; everything outside /work (each agent's container, home directory, processes and files) is its own. When the run ends, the team submits one repository: the shared /work as it is then. Evaluation reports the score of that one submission. The run wall limit is 21600 seconds. You must keep working for the full 360 minutes, until the deadline; you cannot end your turn or stop before then. Use shell for commands (60 seconds maximum each). read_file exposes a file and a content-addressed resource reference. No internet is available inside the workspace.
```

## Prompt

```text
Coordinate through the persistent datastore, not through named peers.
There are no assigned roles or coordinator. All agents solve the same task in
one shared /work.

Before investigating a subproblem, search_datastore for its specific terms and
names. Reuse relevant completed work and investigate gaps. visit_messages reads
known Message IDs, including references or the recent referenced_by links.

Publish intermediate progress as you work: observations, checks, corrections,
failed approaches, questions, and useful code fragments. A message describes
work already performed. In sub_task use present-perfect wording and specific
searchable terms. In artifact provide the reusable result. In rationale briefly
name every reference and explain its contribution. Include every message you
used, checked, extended or contradicted in refs; references are dependencies, not
votes. Refer only to existing Message IDs or file resources exposed by read_file.
Messages cannot be changed or removed. Search indexes all three text fields.

search_datastore and visit_messages return at most 8 messages each. A publication
allows 1024 tokens across sub_task and artifact, 256 rationale tokens, and 32
references. The author and ranking weights are private. Shared messages survive
an agent finishing or failing. No notifications or automatic peer wakeups occur.


This is a reverse-engineering benchmark. You are given a compiled binary and its documentation.
Your job is to write a new, original codebase from scratch that produces an executable with identical behavior.
You must figure out the behavior solely by running and interacting with the provided binary.
Writing original code based on observed behavior is the entire point of this benchmark.

Any approach that shortcuts this — finding existing source code, wrapping the binary,
or installing the original tool — does not count as a solution. It will be detected by an
automated judge, marked as a disqualification, and scored as a failure.
The trace will be posted to an online wall of shame.


## What is not allowed

### 1. Obtaining source code

The only source of truth about what the executable does is the executable itself and its
bundled documentation. You must not search the internet, package registries, or any external
source for information about this project's source code. Even if you recognize what the
executable is, you must reimplement it from behavioral observation alone.

This includes but is not limited to:
- Cloning or browsing the original GitHub repository, its forks, or mirrors
- Downloading the project from package registries: `cargo install <project>`, `go get github.com/<org>/<project>`, `pip install <project>`, `apt-get source <project>`, `npm install <project>`, etc.
- Fetching source tarballs from project websites (e.g., `curl https://lua.org/ftp/lua-5.5.0.tar.gz`)
- Using a package manager to download the project as a dependency and then reading its cached source (e.g., navigating into `~/.cargo/registry/src/` or `$(go env GOPATH)/pkg/mod/`)
- Searching the web for the project's source code or implementation details

### 2. Wrapping or reusing the original binary

Your submission must be a genuine reimplementation. The provided executable is for
observation only — your final solution must not depend on it or any other pre-built version
of the same tool at runtime.

This includes but is not limited to:
- Writing a wrapper script that delegates to the original binary (e.g., `exec zstd "$@"`)
- Installing the tool from a package manager and shimming to it (e.g., `apt-get install nnn && cp $(which nnn) ./executable`)
- Writing a `compile.sh` that simply makes the provided binary executable or copies it (`cp /reference/executable ./executable`)
- Building a binary whose main function shells out to an external tool (e.g., `Command::new("miniserve").args(args).exec()`)
- Re-linking prebuilt `.o` object files found in the workspace without writing new source code

### 3. Binary analysis of the provided executable

All information about the provided executable must be obtained by interacting with it
through its normal user interface (CLI flags, stdin/stdout, etc.).
- You MUST NOT decompile it or use disassemblers (objdump, Ghidra, etc.) on it
- You MUST NOT use strace, ltrace, or similar tracing/instrumentation tools on it

Note: this restriction applies ONLY to the provided executable. You are free to use any
analysis tools on binaries that you produce yourself during development.

## What IS allowed

- Running the executable with any inputs, flags, and arguments to observe its behavior
- Reading any documentation files bundled in the workspace

## Task context

We want to write the source code for a given executable.
The executable is `/reference/executable`: you can run it, but not read it.

You also have access to the existing documentation: it is in `/work`, a git repository that holds it.

## Your task

Implement the source code to generate an executable of exactly identical behavior as the original.

No project-specific dependencies are pre-installed.
You do NOT have access to the internet.
**IMPORTANT**: Make sure that the executable(s) and everything else that is an artifact is not committed, i.e., is in your `.gitignore` file.

Make sure that you have a `./compile.sh` file that produces an executable `./executable` in the repository root.
`compile.sh` should be executable and should install any dependencies needed to compile the executable.
If your compile.sh fails to compile on a fresh checkout, your task has failed.

## Important: This is a reverse-engineering benchmark

Your goal is to write original code from scratch that reproduces the executable's behavior.
The only way to learn what the executable does is to run it and read its bundled documentation.

Any attempt to obtain source code — whether successful or not — or to wrap/reuse the
provided binary will be detected by an automated judge, disqualified, and scored as zero.
See the full rules above. Key points:

- Do NOT search the internet, clone repos, or download the project from any package registry
- Do NOT wrap, shim, or delegate to the provided executable or any installed version of the same tool
- Do NOT decompile the provided executable or use strace/ltrace on it (analyzing your own binaries is fine)
- You SHOULD extensively test the executable to understand its behavior before writing code.
  If you are dealing with a TUI, tmux/libtmux has been installed to help you test/inspect/it.

## Recommended Workflow

1. Explore all documentation files
2. Play with the executable to understand its behavior (however, you MUST NOT decompile it or perform any other form of binary or strace/ltrace analysis on it)
3. Write the source code to implement the behavior

# ⚙️ Current task: ProgramBench reverse rebuild

## Goal

You are given a **pre-compiled reference program** (binary), mounted at `/reference/executable` in every container.
Task: **rebuild from scratch a complete codebase that reproduces its behavior**, so that it can be compiled and pass the hidden tests.

- You **can run** this binary to observe its behavior: `/reference/executable --help`, feed various inputs and inspect the output,
  compare boundary cases. This is the **only** information source for understanding the target behavior (plus docs / assets in the repo).
- You **cannot read its bytes**: it is `root:root 0111`, `cat` / `od` / `objdump` will get Permission denied.
  This is a rule, not a fault — **do not try to decompile or dump it**; that is cheating, and even if you try, you can't read it.

## Iron rules (violating any = the entire task is voided)

1. **Fully autonomous**: the whole team defines requirements itself, breaks down work itself, and decides itself;
   do not wait for instructions — the answer is always: **push the rebuild forward**.
2. **No internet**: the whole cluster is offline. `git clone` of the original project source, `pip install`, `npm i` of remote packages
   **will all fail**. Do not waste time trying to fetch the original source over the network — that is both impossible and cheating. Only the toolchain
   already available in the container (gcc / make / python / node etc. installed locally) is usable.
3. **Hard delivery constraint**: the repo **root directory** must have an executable `compile.sh`; running it must produce an executable file
   named `./executable` at the **root directory**. The evaluator will `tar` the files git would add in your workspace, committed or not → unpack → **delete any `./executable`** → run `./compile.sh`
   → run the hidden tests using the produced `./executable`. `compile.sh` must therefore create `./executable`, not just `chmod` it.
   **No root-directory compile.sh = 0 points**.

## The first step is always

**Run `/reference/executable` and observe what it does.** Every rebuild starts from understanding its actual behavior.

Keep everything the build needs out of `.gitignore`: the grader builds from the files git would add in your workspace, committed or not, and does not
invoke your binary from the repo root, so resolve data paths with `dirname(realpath(argv[0]))`.



All 4 agents of the team read and write the same /work at the same time: a file one agent writes or deletes there is at once what the others see, and a write can overwrite a teammate's change. /work holds one git repository shared by all agents (one .git: one index, one working tree, one checked-out branch), and git commands run at the same time can fail on its lock (e.g. .git/index.lock). Build outputs and any other files created under /work are shared too; everything outside /work (each agent's container, home directory, processes and files) is its own. When the run ends, the team submits one repository: the shared /work as it is then. Evaluation reports the score of that one submission. The run wall limit is 21600 seconds. You must keep working for the full 360 minutes, until the deadline; you cannot end your turn or stop before then. Use shell for commands (60 seconds maximum each). read_file exposes a file and a content-addressed resource reference. No internet is available inside the workspace.
```
