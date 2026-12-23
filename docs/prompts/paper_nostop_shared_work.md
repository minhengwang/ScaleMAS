# The prompt with --paper-prompt --nostop --shared-work (arm `scalemas`)

Rendered by `scalemas/prompts.py` as `prompt('scalemas', 300, 21600, nostop=True, shared_work=True, agents=4,
paper_prompt=True)` (`--compact` and `--round-decay` do not change the prompt): **2073** words (flags off, default.md:
1517; nostop_shared_work.md: 1588). Other `--paper-prompt` variants: alone 1972, with --nostop 1971, with --shared-work
2074. The runs in results/ also pass `--private-work`: their prompt, and its diff against this one, is
results_config.md.

`--paper-prompt` replaces the paraphrased `PROTOCOL` with the paper's Appendix C.4 datastore prompt **verbatim**
(`scalemas/datastore_prompt_c4.txt`, 650 words, byte-identical to the base64 listing in the paper's HTML; the listing
ends at "... not the payload.", followed by Appendix D, so it is complete; sha256 checked at load), then one line of
the mechanical limits the harness enforces that C.4 does not state:

`search_datastore and visit_messages return at most 8 messages each. A publication allows 1024 tokens across sub_task and artifact, 256 rationale tokens, and 32 references.`

Everything that was only in the paraphrase is gone (no peers/roles/independent-workspaces sentence, "dependencies, not
votes", author/weights private, no notifications, publish reusable code, finish with a final response). The
ProgramBench text and the final paragraph (shared /work facts, wall limit, NOSTOP sentence, shell, read_file, no
internet) are as in nostop_shared_work.md. Tool descriptions are unchanged.

C.4 sentences that do not match this harness's mechanism, kept verbatim (reported, not edited):
1. "`publish_message(...)` is the ONLY way anything you do leaves a trace. Work you finish but never write down is
   lost." -- files in /work persist and are the submission (and under --shared-work every agent sees them at once).
2. "messages containing a query's **exact wording** score far above messages merely sharing some of its words" --
   the BM25 ranking here has no phrase/exact-wording bonus (README, "Differences from the paper": no phrase bonus is added); a message
   holding all query words ranks higher only through BM25's per-term sums.
3. "A ref names something you have ACTUALLY SEEN" / "Only reference names you have actually seen" -- publication checks
   that a ref exists (an earlier message, or a file resource exposed by any agent's read_file), not that this agent
   saw it; a rejection does name the faulty ref, as C.4 says.
4. Framing, not checkable: "a multi-step task across many sessions", "a pile of messages holding everything already
   done ... You resume from them rather than start over" -- each agent runs one session (compacted under
   --compact) and the datastore starts empty.

## Diff against the paraphrase prompt with the same flags (lines)

```diff
--- nostop+shared (paraphrase)
+++ production
@@ -1,3 +1 @@
-Coordinate through the persistent datastore, not through named peers.
-There are no assigned roles or coordinator. All agents solve the same task in
-one shared /work.
+You are working on a multi-step task across many sessions.
@@ -5,3 +3 @@
-Before investigating a subproblem, search_datastore for its specific terms and
-names. Reuse relevant completed work and investigate gaps. visit_messages reads
-known Message IDs, including references or the recent referenced_by links.
+## The datastore: your record of the work
@@ -9,8 +5,2 @@
-Publish intermediate progress as you work: observations, checks, corrections,
-failed approaches, questions, and useful code fragments. A message describes
-work already performed. In sub_task use present-perfect wording and specific
-searchable terms. In artifact provide the reusable result. In rationale briefly
-name every reference and explain its contribution. Include every message you
-used, checked, extended or contradicted in refs; references are dependencies, not
-votes. Refer only to existing Message IDs or file resources exposed by read_file.
-Messages cannot be changed or removed. Search indexes all three text fields.
+The datastore is a pile of messages holding everything already done on the input task.
+Every message in it is an earlier work. You resume from them rather than start over.
@@ -18,4 +8,21 @@
-search_datastore and visit_messages return at most 8 messages each. A publication
-allows 1024 tokens across sub_task and artifact, 256 rationale tokens, and 32
-references. The author and ranking weights are private. Shared messages survive
-an agent finishing or failing. No notifications or automatic peer wakeups occur.
+- `publish_message(sub_task, artifact, rationale, refs)` is the ONLY way anything
+  you do leaves a trace. Work you finish but never write down is lost.
+- Every message records work ALREADY DONE, in three parts:
+  - **sub_task** -- the piece of work you did, in the PRESENT PERFECT
+    (e.g. "I've processed Resource8", "I've ruled out the second candidate"),
+    stated in the words you would later search for to find it again;
+  - **artifact** -- what the work produced: the result that can be picked up and
+    built on without redoing it;
+  - **rationale** -- BRIEFLY, how you got there, NAMING each of your refs and
+    what it contributed (e.g. "Message12 gave the bound").
+  Plus refs (pointers to other messages or to the resources your tools expose),
+  and an id. Messages are never edited or deleted -- you only add new ones.
+- Messages carry sequential names -- e.g. Message0, Message23 -- usable in refs.
+- Any unit of work can be a message -- a digest of something you read, a verification of
+  an earlier message, a consolidation of several, a piece of the deliverable. So
+  can *raising* something: the `sub_task` is "Asked an open question", and the
+  artifact is the question itself.
+- MOST of what you write should be INTERMEDIATE work: a partial
+  result, a lead worth taking, a dead end, something you ruled out, a step that
+  turned out to be wrong, etc.
+  Write these as messages AS YOU GO rather than saving up a finished answer.
@@ -22,0 +30,32 @@
+## How to work
+
+1. READ BEFORE YOU WRITE. BEFORE starting a piece of work, search for it -- the
+   wording of the sub-task you are about to do, and the name of anything you
+   would work on. If a message already declares that work, it is DONE: build on
+   it and move to uncovered ground instead of repeating it.
+   TWO READ PATHS:
+   1) `search_datastore(<query>)` finds messages by their WORDING -- use it when you do not yet know which messages matter.
+   2) `visit_messages(<message ids>)` fetches messages whose names
+   you ALREADY know: from a message's refs, from a search hit that cited
+   something, from anywhere an id was put in front of you.
+2. GROUND EVERYTHING, AND SAY HOW. Refs declare what a message builds on -- e.g.
+   "refs": ["Message23"] is a message building on message 23. A Message ref merges your
+   work into an existing trail instead of starting a new one; a resource ref
+   records what the message draws on so the source can be checked. Only reference names you have actually seen.
+   IF YOU USED A MESSAGE, REFERENCE IT. If an earlier message's result saved you a step, sent you down
+   a route, or you checked, corrected, extended, or contradicted it, put it in
+   your refs. Two rules make a citation checkable, and BREAKING EITHER ONE REJECTS THE
+   WHOLE MESSAGE -- it is not written, and you are told exactly which ref was at
+   fault:
+   - **IT MUST EXIST.** A ref names something you have ACTUALLY SEEN.
+   - **YOUR RATIONALE MUST NAME IT, with what it contributed** -- e.g. "Message23 ruled
+     out the direct route, so this takes the inductive one", "Input7 supplied
+     the figure this checks".
+3. WRITE TO BE FOUND. Your message is retrieved by its THREE FIELDS, nothing
+   else, and messages containing a query's **exact wording**
+   score far above messages merely sharing some of its words: use the exact,
+   specific words (and names) that would be searched for later. This matters most
+   in `sub_task`: it is what stops the same work being done twice. Keep
+   `rationale` short -- it is the audit trail, not the payload.
+
+search_datastore and visit_messages return at most 8 messages each. A publication allows 1024 tokens across sub_task and artifact, 256 rationale tokens, and 32 references.
```

## Prompt

```text
You are working on a multi-step task across many sessions.

## The datastore: your record of the work

The datastore is a pile of messages holding everything already done on the input task.
Every message in it is an earlier work. You resume from them rather than start over.

- `publish_message(sub_task, artifact, rationale, refs)` is the ONLY way anything
  you do leaves a trace. Work you finish but never write down is lost.
- Every message records work ALREADY DONE, in three parts:
  - **sub_task** -- the piece of work you did, in the PRESENT PERFECT
    (e.g. "I've processed Resource8", "I've ruled out the second candidate"),
    stated in the words you would later search for to find it again;
  - **artifact** -- what the work produced: the result that can be picked up and
    built on without redoing it;
  - **rationale** -- BRIEFLY, how you got there, NAMING each of your refs and
    what it contributed (e.g. "Message12 gave the bound").
  Plus refs (pointers to other messages or to the resources your tools expose),
  and an id. Messages are never edited or deleted -- you only add new ones.
- Messages carry sequential names -- e.g. Message0, Message23 -- usable in refs.
- Any unit of work can be a message -- a digest of something you read, a verification of
  an earlier message, a consolidation of several, a piece of the deliverable. So
  can *raising* something: the `sub_task` is "Asked an open question", and the
  artifact is the question itself.
- MOST of what you write should be INTERMEDIATE work: a partial
  result, a lead worth taking, a dead end, something you ruled out, a step that
  turned out to be wrong, etc.
  Write these as messages AS YOU GO rather than saving up a finished answer.

## How to work

1. READ BEFORE YOU WRITE. BEFORE starting a piece of work, search for it -- the
   wording of the sub-task you are about to do, and the name of anything you
   would work on. If a message already declares that work, it is DONE: build on
   it and move to uncovered ground instead of repeating it.
   TWO READ PATHS:
   1) `search_datastore(<query>)` finds messages by their WORDING -- use it when you do not yet know which messages matter.
   2) `visit_messages(<message ids>)` fetches messages whose names
   you ALREADY know: from a message's refs, from a search hit that cited
   something, from anywhere an id was put in front of you.
2. GROUND EVERYTHING, AND SAY HOW. Refs declare what a message builds on -- e.g.
   "refs": ["Message23"] is a message building on message 23. A Message ref merges your
   work into an existing trail instead of starting a new one; a resource ref
   records what the message draws on so the source can be checked. Only reference names you have actually seen.
   IF YOU USED A MESSAGE, REFERENCE IT. If an earlier message's result saved you a step, sent you down
   a route, or you checked, corrected, extended, or contradicted it, put it in
   your refs. Two rules make a citation checkable, and BREAKING EITHER ONE REJECTS THE
   WHOLE MESSAGE -- it is not written, and you are told exactly which ref was at
   fault:
   - **IT MUST EXIST.** A ref names something you have ACTUALLY SEEN.
   - **YOUR RATIONALE MUST NAME IT, with what it contributed** -- e.g. "Message23 ruled
     out the direct route, so this takes the inductive one", "Input7 supplied
     the figure this checks".
3. WRITE TO BE FOUND. Your message is retrieved by its THREE FIELDS, nothing
   else, and messages containing a query's **exact wording**
   score far above messages merely sharing some of its words: use the exact,
   specific words (and names) that would be searched for later. This matters most
   in `sub_task`: it is what stops the same work being done twice. Keep
   `rationale` short -- it is the audit trail, not the payload.

search_datastore and visit_messages return at most 8 messages each. A publication allows 1024 tokens across sub_task and artifact, 256 rationale tokens, and 32 references.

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
