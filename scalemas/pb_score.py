#!/usr/bin/env python3
"""Official ProgramBench scoring: the package's own evaluation and its own verdicts (used by score.py).

A *source* is a directory holding <instance>/submission.tar.gz, the layout ``programbench eval`` reads and writes
<instance>/<instance>.eval.json into::

    rows = score([run_dir / "official" / "shared"], "gabotechs__dep-tree.60a95a2")   # evaluates, then scores
    rows[str(run_dir / "official" / "shared")]["score"]   # None, with "invalid": why, if no valid evaluation

Everything is the package's own (programbench==PB_VERSION, run with uvx):
- ``programbench eval`` re-evaluates by itself what its existing eval.json lacks
  (``eval_batch.get_branches_to_eval``: no eval.json, an instance error, a branch missing or with
  errors, an expected test not run) and keeps what is complete; ``again``: ``--force``.
- the score is over the instance's manifest only: the tests of its active branches less its
  ignored tests (the package's tests.json), each passed or not. The package's own
  ``score_instance`` counts every test its JUnit XML holds, tests a submission ships itself
  included, which inflates it (kept as ``package_score``; ``n_unlisted`` such tests).
Ours (``decide``) is whether the eval.json is an evaluation of the submission at all. Every
failure it records is sorted by its cause, explicitly (``branch_error_cause``, ``NOT_RUN``):
- of what is evaluated: a valid score, 0 or more, its tests counted as failed and the row saying
  how many and why (``not_run``). The package's codes for a step on the submitted executable
  (``SUBMISSION_ERRORS``); a test module that could not be collected (its import runs the
  program: go-critic panics at start-up), or whose import ended the whole collection (a module
  that exits on the program's output: pytest's internal error during collection, every test
  of that branch not run); a test run the program kept past the
  package's time limit; and a branch of the official image that fails the same way for every
  submission (``BENCHMARK_BROKEN``: ethabi);
- of the evaluation: no score, ``invalid`` says why, and the package evaluates it again on the
  next scoring. No eval.json or an unreadable one, an instance error of another code (a docker
  timeout), an active branch the evaluation never reached, a manifest test with no result, a
  test the run dropped (``missing_from_junit_xml`` without a collection failure: an xdist
  worker crash under load), a test the parser could not read (``system_error``), and any other
  branch error (a results copy that timed out, a test run that wrote no results for a reason
  not known to be the benchmark's).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

#: Pinned to the programbench release every score in results/ used.
PB_VERSION = "1.2.5"
PB = ("uvx", "--from", f"programbench=={PB_VERSION}")
#: The package's settings, in code and in every row (an infra limit only: docker commit of a
#: compiled multi-GB image takes 170-300+ s, and the package's default 300 s fails the eval).
PB_ENV = {"PROGRAMBENCH_DOCKER_RUN_TIMEOUT": "1800", "PROGRAMBENCH_DOCKER_CP_TIMEOUT": "1800"}
PB_IMAGE_TAG = "task_cleanroom_v6"
SUBMISSION_ERRORS = ("no_submission", "compile_failed", "copy_executable_failed",
                     "hash_executable_failed", "no_executable_hash", "restore_executable_failed",
                     "verify_executable_hash_failed", "executable_hash_mismatch")
#: The branch error of a test run whose results file is not there (docker's words; a copy that
#: timed out says otherwise): pytest exited without writing it.
NO_RESULTS = ("results_read_failed", "Could not find the file")
#: Branches of the official images whose test run fails the same way for every submission, so
#: their tests count as failed for every arm, as programbench's own score counts them: by
#: (instance, branch), what fails. Each was read in the package's log of the run.
BENCHMARK_BROKEN = {
    ("rust-ethereum__ethabi.b1710ad", "7f66c86dd224"):
        "pytest exits while it loads the image's libtmux plugin ('Marks cannot be applied to "
        "fixtures'), before it collects anything of the workspace, and writes no results",
}
#: A not_run test's cause (the package's ``error_code``; "collection_failure": its test module
#: was not collected) -> whether it is a failure of what is evaluated (counted as failed) or of
#: the evaluation. A cause that is a branch error's code follows that error
#: (``branch_error_cause``); any cause not here is the evaluation's.
NOT_RUN = {"collection_failure": True, "missing_from_junit_xml": False}

#: Run in the package's environment: for each eval.json, its verdicts on the manifest.
VERDICTS = r"""
import json, sys
from pathlib import Path
from programbench.eval.eval import EvaluationResult
from programbench.eval.eval_batch import get_branches_to_eval
from programbench.submission import score_instance
from programbench.utils.load_data import (get_active_branches, get_ignored_tests,
                                          load_all_instances)
files, iid = json.loads(sys.argv[1]), sys.argv[2]


def aborted_at_import(text):
    # pytest's internal error raised while collection imported a test module: a module that
    # runs the program at import and exits on its output, a collection failure
    return "pytest_collection" in text and "_find_and_load" in text
inst = next(i for i in load_all_instances() if i["instance_id"] == iid)
active, ignored = get_active_branches(inst), get_ignored_tests(inst)
tests = {b: inst.get("branches", {})[b]["tests"] for b in active if b in inst.get("branches", {})}
manifest = {f"{b}/{t}" for b, names in tests.items() for t in names} - ignored
out = {}
for key, f in files.items():
    f = Path(f)
    if not f.exists():
        out[key] = {"exists": False}
        continue
    try:
        todo = get_branches_to_eval(eval_json=f, all_test_branches=active,
                                    tests_by_branch=tests, ignored_tests=ignored)
        result = EvaluationResult.model_validate_json(f.read_text())
        package = score_instance(f, inst)
    except Exception as e:     # as the package's own summary does (eval_batch._summarize_instance)
        out[key] = {"exists": True, "to_evaluate": active, "error_code": type(e).__name__}
        continue
    got = {t.full_name: t for t in result.for_branches(active).without_ignored(ignored)}
    resolved = sum(got[n].is_resolved for n in manifest if n in got)
    uncollected = {}               # by branch: the test modules pytest could not collect
    for t in result.test_results:
        if t.status == "error" and t.extra.get("message") == "collection failure":
            uncollected.setdefault(t.branch, []).append(t.name + ".")
        elif t.name == "pytest.internal" and aborted_at_import(t.extra.get("text", "")):
            uncollected.setdefault(t.branch, []).append("")    # every test of the branch
    not_run, missing = {}, {}
    for n in sorted(manifest):
        branch, name = n.split("/", 1)
        if n not in got:
            missing[branch] = missing.get(branch, 0) + 1
        elif got[n].status == "not_run":
            why = got[n].extra.get("error_code", "not_run")
            if why == "missing_from_junit_xml" and name.startswith(tuple(uncollected.get(branch, ()))):
                why = "collection_failure"
            counts = not_run.setdefault(branch, {})
            counts[why] = counts.get(why, 0) + 1

    def test_run(details):
        # The package's log of the branch: its run_tests step before the failed results_read.
        for i, step in enumerate(result.log):
            if step.get("step") == "results_read" and step.get("returncode") \
                    and (step.get("output") or "").strip() == (details or "").strip():
                runs = [x for x in result.log[:i] if x.get("step") == "run_tests"]
                if runs:
                    return {"returncode": runs[-1].get("returncode"),
                            "timed_out": "timed out" in (runs[-1].get("exception_info") or "")}
        return None
    out[key] = {"exists": True, "instance": iid, "to_evaluate": todo,
                "error_code": result.error_code,
                "score": resolved / len(manifest) if manifest else 0.0,
                "n_tests": len(manifest), "n_resolved": resolved,
                "missing": missing, "not_run": not_run,
                "n_system_errors": sum(got[n].status == "system_error" for n in manifest if n in got),
                "n_unlisted": len(set(got) - manifest), "package_score": package,
                "scored": {b: sum(n.startswith(b + "/") for n in manifest) for b in active},
                "unevaluated": [b for b in active if b not in result.test_branches],
                "test_branch_errors": {b: [{"code": e.error_code, "details": e.error_details,
                                            "test_run": test_run(e.error_details)} for e in errs]
                                       for b, errs in result.test_branch_errors.items()
                                       if b in active}}
print(json.dumps(out))
"""


def settings(docker_cpus: int) -> dict[str, Any]:
    return {"programbench": PB_VERSION, "image_tag": PB_IMAGE_TAG, **PB_ENV,
            "docker_cpus": docker_cpus}


def decide(v: dict[str, Any]) -> str | None:
    """Why the verdicts ``v`` on one eval.json are no evaluation of the submission, or None
    (module docstring: each failure sorted by its cause, the evaluation's or what it evaluated).
    A branch none of whose tests is scored (every one of them in the ignored tests: ``scored``
    0) cannot change the score, so what happened to it never voids it (e.g. csview's branch
    efa8c407dbe3, whose two tests are both ignored and whose pytest crashed loading a plugin);
    verdicts without ``scored`` are judged on every active branch."""
    if not v.get("exists"):
        return "no eval.json"
    if v.get("error_code"):
        return None if v["error_code"] in SUBMISSION_ERRORS else f"evaluation error {v['error_code']}"
    scored = v.get("scored")
    if scored is not None:                       # only branches with scored tests count
        v = {**v, "unevaluated": [b for b in v.get("unevaluated") or [] if scored.get(b, 1)],
             "test_branch_errors": {b: e for b, e in (v.get("test_branch_errors") or {}).items()
                                    if scored.get(b, 1)},
             "not_run": {b: c for b, c in (v.get("not_run") or {}).items() if scored.get(b, 1)},
             "missing": {b: n for b, n in (v.get("missing") or {}).items() if scored.get(b, 1)}}
    if v.get("unevaluated"):
        return f"incomplete: branch(es) {', '.join(v['unevaluated'])} not evaluated"
    errors = v.get("test_branch_errors", {})
    causes = {b: [branch_error_cause(v.get("instance", ""), b, e) for e in errs]
              for b, errs in errors.items()}
    if own := [f"{b}: {e['code']}" for b, errs in errors.items()
               for e, cause in zip(errs, causes[b]) if cause is None]:
        return f"evaluation error on branch {'; '.join(own)}"
    for b, counts in v.get("not_run", {}).items():
        codes = {e["code"] for e in errors.get(b, [])}
        if dropped := {why: n for why, n in counts.items()
                       if why not in codes and not NOT_RUN.get(why, False)}:
            return f"incomplete: tests not run on branch {b} {dropped}"
    if missing := {b: n for b, n in v.get("missing", {}).items() if not errors.get(b)}:
        return f"incomplete: manifest tests with no result {missing}"
    if v.get("n_system_errors"):
        return f"evaluation error: {v['n_system_errors']} test result(s) the package could not read"
    return None


def branch_error_cause(instance: str, branch: str, error: dict[str, Any]) -> str | None:
    """Why a branch error is a failure of what is evaluated (its tests then count as failed),
    or None when it is the evaluation's."""
    code, details = error["code"], error.get("details") or ""
    if code in SUBMISSION_ERRORS:
        return f"the submitted executable: {code}"
    if (code, NO_RESULTS[1] in details) != (NO_RESULTS[0], True):
        return None
    if (error.get("test_run") or {}).get("timed_out"):
        return "the program kept the test run past the package's time limit"
    if (instance, branch) in BENCHMARK_BROKEN:
        return f"the official image, for every submission: {BENCHMARK_BROKEN[instance, branch]}"
    return None


def verdicts(sources: list[Path], instance: str) -> dict[str, dict[str, Any]]:
    files = {str(s): str(s / instance / f"{instance}.eval.json") for s in sources}
    done = subprocess.run([*PB, "python", "-c", VERDICTS, json.dumps(files), instance],
                          check=True, capture_output=True, text=True, env={**os.environ, **PB_ENV})
    return json.loads(done.stdout.strip().splitlines()[-1])


def evaluate(sources: list[Path], instance: str, *, workers: int = 4, docker_cpus: int = 2,
             again: bool = False) -> None:
    """``programbench eval`` of the sources: it evaluates what is not complete, ``again`` all."""
    subprocess.run([*PB, "programbench", "eval", *map(str, sources), "-w", str(workers),
                    "--docker-cpus", str(docker_cpus), "--image-tag", PB_IMAGE_TAG,
                    "--filter", instance, *(["--force"] if again else [])],
                   check=False, env={**os.environ, **PB_ENV})


def score(sources: list[Path], instance: str, *, workers: int = 4, docker_cpus: int = 2,
          again: bool = False, run_eval: bool = True) -> dict[str, dict[str, Any]]:
    """By source: {"score": the official score or None, "invalid": why not (``decide``), the
    package's verdicts and the settings}."""
    if not sources:
        return {}
    if run_eval:
        evaluate(sources, instance, workers=workers, docker_cpus=docker_cpus, again=again)
    out = {}
    for key, v in verdicts(sources, instance).items():
        why = decide(v)
        out[key] = {**v, "score": None if why else v["score"],
                    "invalid": why, **settings(docker_cpus)}
    return out
