"""The ProgramBench part of the agent prompt.

Three parts, joined by blank lines in scalemas/prompts.py:

1. ``PB_RULES``: the official ProgramBench task text (the rules, the task context and the recommended workflow, as in
   ProgramBench's mini-swe-agent configuration), adapted only where this harness differs: the documentation is in
   ``/work``, a git repository, and the submission is the files in ``/work`` when the run ends (scalemas/pack_ws.py),
   so the text gives no instruction to commit or push.
2. Agensh's ProgramBench ``objective.txt`` and
3. ``delivery.txt`` (scalemas/agensh_programbench/, copied unchanged from microsoft/Agensh at commit 2dae4e14,
   ``tasks/programbench/prompts/``; MIT, see THIRD_PARTY_NOTICES.md), with the substitutions in
   ``AGENSH_SUBSTITUTIONS``. Each substitution states a fact of this setup instead of Agensh's: where the reference
   executable is, what the grader takes (the files git would add in the workspace, committed or not; any
   ``./executable`` removed), and that there is no chat server.

We gave this same ProgramBench text to every multi-agent system we compared on ProgramBench, so that they all get the
same task description.
"""
from pathlib import Path

PB_RULES = """\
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
"""

AGENSH_DIR = Path(__file__).resolve().parent / "agensh_programbench"
AGENSH_SUBSTITUTIONS = {
    "objective.txt": [
        # (old, new, how many times it occurs)
        ("/opt/pbench/executable", "/reference/executable", 3),
        (', do not ask on mattermost "what to do next"', "", 1),
        ("The evaluator will `tar` your repo HEAD → unpack → **delete any committed `./executable`**",
         "The evaluator will `tar` the files git would add in your workspace, committed or not → unpack → "
         "**delete any `./executable`**", 1),
    ],
    "delivery.txt": [
        ("Commit everything the build needs: the grader builds from a fresh clone of `main` and does not",
         "Keep everything the build needs out of `.gitignore`: the grader builds from the files git would add in "
         "your workspace, committed or not, and does not", 1),
    ],
}


def agensh_text(name: str) -> str:
    """An Agensh task-pack file as given to the agents: the copy with its documented substitutions (each must occur
    exactly as often as listed)."""
    text = (AGENSH_DIR / name).read_text(encoding="utf-8")
    for old, new, n in AGENSH_SUBSTITUTIONS[name]:
        if text.count(old) != n:
            raise ValueError("%s: %r occurs %d times, not %d" % (name, old, text.count(old), n))
        text = text.replace(old, new)
    return text.rstrip("\n")


def task_parts() -> list:
    """The ProgramBench part of the prompt: the official text, then Agensh's objective and delivery texts."""
    return [PB_RULES.rstrip(), agensh_text("objective.txt"), agensh_text("delivery.txt")]
