# ScaleMAS on ProgramBench (unofficial reproduction)

This is an **unofficial reproduction** of **ScaleMAS**, the multi-agent method of
[*Scaling Multi-Agent Intelligence with Substrate-Centric Coordination* (arXiv:2610.16120)](https://arxiv.org/abs/2610.16120),
adapted to the [ProgramBench](https://pypi.org/project/programbench/) benchmark. We wrote it from the paper (§2 and
Appendix C) because no official code had been released when we wrote it. **It is not the authors' code** and is not
affiliated with them; where the paper leaves a detail open, the choice here is ours (see
[Differences from the paper](#differences-from-the-paper)).

The repository contains the runner, the official scoring wrapper, the Docker image recipe, tests, and the scores,
submissions and full trajectories of our 4-agent runs on 10 ProgramBench tasks ([results/](results/README.md)).

## Contents

- [The method in brief](#the-method-in-brief)
- [Differences from the paper](#differences-from-the-paper)
- [Requirements](#requirements)
- [Quickstart](#quickstart)
- [Opt-in flags](#opt-in-flags)
- [Budgets, stopping and failures](#budgets-stopping-and-failures)
- [Outputs of a run](#outputs-of-a-run)
- [Results](#results)
- [Security model of the containers](#security-model-of-the-containers)
- [Tests](#tests)
- [Repository layout](#repository-layout)
- [License, third-party material and citation](#license-third-party-material-and-citation)

## The method in brief

ScaleMAS agents coordinate **only through a shared, append-only datastore**. Each agent has three coordination tools:

- `publish_message(sub_task, artifact, rationale, refs)` adds a message (`Message0`, `Message1`, ...) describing work
  already done: what was done, the reusable result, and a short rationale that names every reference it cites.
- `search_datastore(query)` returns at most 8 messages, ranked by BM25 relevance plus a *citation weight*: a message
  gains weight each time a later message cites it, and all weights decay over time.
- `visit_messages(message_ids)` reads up to 8 messages by address, with their references and most recent
  back-references.

There is no leader, no role assignment, no direct messaging between agents and no agent spawning. Each agent runs the
upstream **mini-swe-agent 2.4.6 `DefaultAgent`** loop, unmodified, with Model and Environment adapters for the OpenAI
Responses API and for these tools. Besides the three coordination tools each agent has `shell` (a command in its
container, 60 s limit) and `read_file` (up to 16000 characters of a `/work` file, plus a content-addressed `File:<sha256>`
resource that messages can cite). API keys stay on the host; agents run in Docker containers without network.

### Implemented method

| Component | Implementation |
|---|---|
| Datastore | Append-only `Message0`, `Message1`, …; sub-task, artifact, rationale, refs |
| Retrieval | BM25 over all three text fields; k1=1.5, b=0.75 |
| Ranking | weight + BM25 / maximum BM25; only positive lexical matches; older ID wins ties |
| Citation weights | Start at 0; unique cited messages gain 0.3 × (1 − weight); decay by 0.98 each group action (`--round-decay`: 0.98 per round of all agents) |
| Read limits | At most 8 messages per search/visit, 8 most recent reverse-reference addresses |
| Publication limits | 1024 tokens across sub-task + artifact; 256 rationale tokens; at most 32 refs |
| Reference validation | Existing earlier message or exposed file resource; the rationale must contain the ref's name followed by more text (a mechanical check, not a judgment of the explanation) |
| Visibility | Neither author nor citation weight appears in tool results |
| Failure isolation | One agent's error/final answer does not remove messages or stop peers |
| Ablations | `--arm no_weight` removes citation weight from ranking; `--arm nocomm` removes the datastore tools |

`read_file` reads files of at most 1 MiB from `/work`; use `shell` for other files. References and reverse
references are addresses, not recursively expanded bodies. The code is in [`scalemas/store.py`](scalemas/store.py)
(datastore), [`scalemas/prompts.py`](scalemas/prompts.py) (prompt and tools), [`scalemas/mini.py`](scalemas/mini.py)
(mini-swe-agent adapters) and [`scalemas/runtime.py`](scalemas/runtime.py) (containers, API client, budgets).

## Differences from the paper

**Benchmark.** The paper evaluates SWE-bench, FATE, BrowseComp-Plus and Contradiction Audit; **ProgramBench is our
adaptation**. A ProgramBench task gives a compiled executable and its documentation; the agents must write a new
codebase whose `./compile.sh` builds an executable with identical behaviour, scored by hidden tests. Here:

- Each agent's prompt is the coordination text, then the ProgramBench text, then a paragraph of harness facts
  (rendered in full in [docs/prompts/](docs/prompts/)). The ProgramBench text
  ([`scalemas/task_text.py`](scalemas/task_text.py)) is the official ProgramBench task text, followed by the
  ProgramBench `objective.txt` and `delivery.txt` of [Agensh](https://github.com/microsoft/Agensh), with a few
  substitutions that state this setup's facts: the reference executable is `/reference/executable` (root-owned,
  execute-only); the submission is the files git would add in the agent's `/work`, committed or not
  ([`scalemas/pack_ws.py`](scalemas/pack_ws.py)), scored by the official evaluation (which removes any `./executable`
  before running `./compile.sh`); there is no chat server.
- The first user message is `Solve the ProgramBench task <task id> in /work.`
- Scoring is the official ProgramBench 1.2.5 evaluation: the share of the task's listed tests that pass
  ([`scalemas/pb_score.py`](scalemas/pb_score.py)).

**The default mode is close to the paper.** With no opt-in flags, each agent has its own workspace and its own submission,
and stops at its final answer or its action/turn limit (`--actions 300`, `--steps 400`); `score.py` reports each
agent's score, their mean and the oracle best-of-N. The coordination text is then a paraphrase of the paper's
Appendix C.4 datastore prompt; `--paper-prompt` uses the C.4 text verbatim instead (followed by one line stating the
mechanical limits the harness enforces), and `--round-decay` makes the decay 0.98 per round of all agents (our reading
of the paper's "at every step of the group"; see below). `--paper-prompt --round-decay` without the other flags is the
configuration closest to the paper.

**What we ran is not the default.** Our results use
`--paper-prompt --round-decay --nostop --shared-work --private-work --compact --compact-at 200000`. The flags
`--nostop`, `--shared-work`, `--private-work` and `--compact` **depart from the paper**: the 4 agents share one
`/work` and the team submits that one repository (not best-of-4); no agent stops at a final answer, every agent is
kept running until the 6-hour deadline; contexts are compacted at 200k tokens; each agent also has a private
`/mywork` that is never submitted. We added them so that ScaleMAS runs under the same conditions as the other
multi-agent systems we compared it with on ProgramBench: one team submission, running until the deadline. These
flags and the prompt sentences they add follow s3 ([arXiv 2611.08615](https://arxiv.org/abs/2611.08615)). Each is
described in [Opt-in flags](#opt-in-flags); every prompt change they make is listed in [docs/prompts/](docs/prompts/).
In our runs, a large share of the agents' time under `--nostop` went to retrying truncated model responses; see
[results/README.md](results/README.md#agent-time-truncated-responses-and-waiting).

**Other choices the paper leaves open, or where we differ:**

- The paper runs ScaleMAS on mini-SWE-agent only for SWE-bench Verified and on a smolagents ReAct loop for its other
  benchmarks; we use mini-swe-agent throughout. The paper's message limit is 256 or 1,024 tokens depending on the
  benchmark; we use 1,024. The paper keeps the full history on SWE-bench and summarizes it periodically on its other
  benchmarks; here history is kept in full unless `--compact` is given.
- Model and reasoning effort are our choice (`gpt-6-luna`, effort `high`), not the paper's backbones. Temperature is
  not sent (reasoning-model compatibility). `--seed` is a repeat label only: the Responses API call has no seed.
- Single-agent control flow is mini-swe-agent 2.4.6's unmodified `DefaultAgent` (`run`, `step`, `query`, action
  dispatch, message accumulation, trajectory saving), with our own Model/Environment adapters instead of its stock
  bash-only tools, SWE-bench prompts and LiteLLM. Without `--compact` the full history, including encrypted reasoning
  items, is kept; there is no summarization or silent truncation.
- The harness is asynchronous: one thread per agent runs the mini-swe-agent loop; API calls, budgets, datastore
  updates and container processes run on one shared asyncio loop, so datastore updates are serialized. A group
  decay step is each dispatched tool action of any agent, including a rejected one; decay precedes the action's
  citation boost. The paper says weights decay "at every step of the group" and that agents run asynchronously, so
  what a step is in wall-clock terms is our choice. By default a step is one action of any agent, so a round of N
  actions decays by 0.98^N; `--round-decay` uses 0.98^(1/N) per action so that a round of N actions decays by 0.98. `--steps` counts model turns per agent, not a synchronous barrier.
- BM25 uses lowercase Unicode word tokens and the positive `log(1 + ...)` IDF. **No phrase bonus is added** (C.4's
  prompt says exact wording scores far above shared words; here it ranks higher only through BM25's per-term sums).
- A separate 256-token cap on the rationale bounds read sizes (the paper asks for a short rationale without a number).
  Publication token counts use `tiktoken`'s `o200k_base`, not the paper model's tokenizer. Citation checking is
  mechanical (the ref exists and the rationale contains its name followed by more text); no LLM judges whether the
  explanation is true.
- API concurrency defaults to 2 and is capped at 4 model requests in flight per run (all agents together; FIFO). It
  affects wall-time throughput: record it and match it across comparisons. API errors are not retried (except
  transient ones under `--nostop`), and no replacement agents are created.

## Requirements

- A Linux host with Docker (you must be able to run `docker` without sudo). No GPU.
- Python 3.10+ for running agents (`--dry-run` works with Python 3.9+ and needs no dependencies).
- [`uv`](https://docs.astral.sh/uv/) (for `uvx`), used to fetch ProgramBench test data and run the official scoring.
  Install it with `curl -LsSf https://astral.sh/uv/install.sh | sh` (it goes to `~/.local/bin`; put that on your `PATH`).
- An OpenAI API key with access to the model you choose (default `gpt-6-luna`), or an OpenAI-compatible endpoint
  for the Responses API.
- CPU and memory for the containers: agents × `--cpus-per-agent` / `--memory-per-agent`, plus headroom. Our
  configuration needs 10 CPUs and 24 GB for the agents, and 10 CPUs for scoring.

## Quickstart

All commands run from the repository root.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Cache the tokenizer before starting an experiment.
.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
```

Prepare one task: pull the official cleanroom image, build the agent image on top of it, and sync the task's test
data for scoring. The task IDs we used are in [`tasks/eval10.txt`](tasks/eval10.txt); its `dev` tasks are good for
smoke tests.

```bash
TASK=gabotechs__dep-tree.60a95a2
docker pull "programbench/${TASK/__/_1776_}:task_cleanroom_v6"
bash docker/build_image.sh "$TASK"
uvx --from programbench==1.2.5 programbench blob sync "$TASK"
```

`docker/build_image.sh` only moves the reference executable to `/reference/executable`, turns the documentation into
a fresh git repository in `/work` owned by a non-root user, and adds the submission packer; it installs nothing else.
Runs never pull images: the image must exist locally (tag `scalemas-pb/<task>:agent`, the default `--image`).

**1. Inspect the configuration** (no Docker, no API call, no files written). This prints the settings, the tool
definitions and the full prompt:

```bash
python3 run.py --task "$TASK" --out runs/dry --dry-run
```

**2. Check the containers** (Docker, no API call): starts the agent containers, runs the shared-workspace
self-checks, and exports the initial workspace.

```bash
.venv/bin/python run.py --task "$TASK" --out runs/check --check-environment --shared-work --private-work
```

**3. A short smoke run** (makes paid API calls; two agents, five minutes, eight actions each):

```bash
export OPENAI_API_KEY=...        # stays on the host; never enters a container
.venv/bin/python run.py --task "$TASK" --out runs/smoke --agents 2 --wall 300 --actions 8 \
  --max-output-tokens 4096 --total-output-tokens 32768
.venv/bin/python score.py runs/smoke --docker-cpus 4
```

Eight actions are not enough to build anything, so this smoke run is expected to score 0%; it only checks that the
agents, the API calls, the packing and the official scoring all work end to end. (A 10-minute, 2-agent run with the
flags of our results scored 58.8% on dep-tree in our test.)

To route calls through your own metering proxy or another Responses-compatible endpoint, set `OPENAI_BASE_URL` (or
`--base-url`, including its `/v1` prefix) and the key that endpoint expects.

### Full 6-hour run (the configuration of these results)

This is the command that matches every setting in our runs' `run.json` (see [results/README.md](results/README.md)):

```bash
.venv/bin/python run.py --task "$TASK" --out "runs/scalemas_$TASK" \
  --agents 4 --seed 1 --model gpt-6-luna --effort high --wall 21600 \
  --max-output-tokens 16384 --total-output-tokens 24000000 \
  --api-concurrency 4 --api-timeout 600 --cpus-per-agent 2.5 --memory-per-agent 6g \
  --paper-prompt --round-decay --nostop --shared-work --private-work --compact --compact-at 200000
.venv/bin/python score.py "runs/scalemas_$TASK" --docker-cpus 10
```

`--actions` and `--steps` keep their defaults (300 and 400) but are not applied under `--nostop`. Our runs also
pinned each run's containers to 10 CPUs with `--cpuset` (e.g. `--cpuset 0-9`), which is optional. Each of our runs
cost $9–21 at list price (mean $16.65, see [Results](#results)).

To run all 10 tasks, prepare each task as above and loop over the list:

```bash
grep -v '^#' tasks/eval10.txt | awk '{print $1}' | while read -r TASK; do
  .venv/bin/python run.py --task "$TASK" --out "runs/scalemas_$TASK" ...   # the flags above
done
```

An 8-agent team with at most 4 model calls in flight is `--agents 8 --api-concurrency 4`: every model request of
the run passes one first-come-first-served gate (`scalemas/runtime.py`, `Gate`), logged in `<run>/gate.jsonl` and
summarized in `result.json` (`gate`).

## Opt-in flags

All are off by default. Off, the prompt, tools and control flow are the default mode's
([docs/prompts/default.md](docs/prompts/default.md); `tests/test_nostop_shared.py` checks this).

- **`--paper-prompt`** replaces the paraphrased coordination text with the paper's Appendix C.4 datastore prompt,
  verbatim ([`scalemas/datastore_prompt_c4.txt`](scalemas/datastore_prompt_c4.txt), 650 words, sha256-checked at
  load), followed by one line with the limits the harness enforces that C.4 does not state (8 messages per
  search/visit; 1024 tokens across sub-task + artifact; 256 rationale tokens; 32 refs). Four C.4 statements do not
  match this harness exactly and are kept verbatim; they are listed in
  [docs/prompts/paper_nostop_shared_work.md](docs/prompts/paper_nostop_shared_work.md).
- **`--round-decay`**: each action decays citation weights by 0.98^(1/N) (N = `--agents`), so a round of N actions
  decays by 0.98. This reads the paper's "at every step of the group" as one action of each agent (the paper's agents
  run asynchronously); `run.json` records `decay_per_action`.
- **`--nostop`**: every step request has `tool_choice: "required"`. A response without a function call does not end
  the agent: the next request goes on the same history, immediately for the first two in a row, then after 30, 60,
  120, 120 ... s (`nostop_nocall` rows in the trajectory). This includes responses the API returns as `incomplete`
  (for example `max_messages` or `max_output_tokens`) before any function call: they are dropped and the identical
  history is sent again, so a response that is truncated again keeps the agent waiting. In our runs this happened
  often (about 44% of agent time; see [results/README.md](results/README.md#agent-time-truncated-responses-and-waiting)).
  The action and step limits are not applied. A transient
  request failure (HTTP 408/409/429 without `insufficient_quota`, 5xx, timeouts, dropped connections) is sent again
  after 15, 30, 60, 120, 120 ... s until the deadline. So an agent ends only at the wall deadline, the shared output
  token or dollar budget, a spending cap (`spending_cap`), a final API error, or (without `--compact`) the context
  window. The prompt gains one sentence ("You must keep working for the full N minutes, until the deadline; you
  cannot end your turn or stop before then.") and loses the sentences about final responses and action limits, plus
  the words of Agensh's text that say the team "finishes itself" ([docs/prompts/nostop.md](docs/prompts/nostop.md)).
- **`--compact`** (`--compact-at`, default 200000): before a step, if the history's estimated size (the last
  response's input tokens plus new characters / 3) reaches the threshold, one summary request (`tool_choice:
  "none"`) asks the agent to summarize its work; the history becomes the system prompt, the task line, and the
  summary. If no summary comes back, the history is shrunk instead (older reasoning items, then the oldest tool
  outputs, then the oldest turns). The prompt says nothing about compaction. The trajectory keeps the full,
  uncompacted record (`compaction` rows).
- **`--shared-work`** (needs a communication arm): one named Docker volume is mounted as `/work` in every agent's
  container; Docker fills it from the image's `/work`. Before the clock starts, a self-check proves that a file one
  agent writes is what the next agent reads and can remove, and that every container can use the one git
  repository. At the end every agent container is stopped and the volume is packed once:
  `official/shared/<task>/submission.tar.gz`, the run's only submission; `score.py` reports its score alone (never a
  best-of-N). The prompt replaces the independent-workspace statements with four sentences of facts about the shared
  `/work` ([docs/prompts/shared_work.md](docs/prompts/shared_work.md)).
- **`--private-work`** (needs `--shared-work`): each agent also gets its own `/mywork`, a volume filled from the
  image's `/work` (same files and git history), mounted in that agent's container only. At the end each `/mywork` is
  packed apart into `official/private/agent_<i>/` for reference; it is never the submission or the score
  (`score.json` `private_final` / `private_max` / `private_mean`). The prompt gains one sentence and one clause
  ([docs/prompts/results_config.md](docs/prompts/results_config.md), the exact prompt of our runs).

## Budgets, stopping and failures

- `--wall` is a ceiling. Without `--nostop` an agent stops at its final answer, its action or turn limit, an API
  failure, or the shared output budget; the run ends when all agents have stopped or at the deadline. An agent that
  reaches its action limit gets one last model response with tools disabled, if time and budget remain.
- `--total-output-tokens` is a budget shared by all agents, reasoning tokens included. Each call reserves its full
  `--max-output-tokens` before it is sent, so concurrent calls can never overspend it.
- `--usd D` adds a conservative shared dollar cap for the official `gpt-6-luna` standard tier only (it requires the
  official API URL). Each call reserves the entire 1,050,000-token context plus its maximum output at $0.275/M input
  and $0.825/M output (official rates checked on 20 November 2026, with all premiums); `result.json`
  `dollar_budget` is an upper bound, not an invoice. Admission may stop short of D when another maximum-size call
  cannot fit. It does not cover your machine costs.
- Failed or ambiguous calls keep their reservation and are not retried automatically (outside `--nostop`).
  Cancellation cannot recall a request the provider has already received.
- SIGINT/SIGTERM stop generation, export the work and remove the containers. Exporting restarts only the
  container's idle entry point, so no background agent process can change the packed work. A nonzero exit status
  means: read `result.json` (partial runs still keep their submissions). Never reuse an output directory; there is no
  resume.

## Outputs of a run

`run.py --out DIR` creates `DIR` and writes:

- `run.json` (every setting), `fingerprint.json` (sha256 of every source file), `prompt.txt` (the system prompt);
- `datastore.jsonl` (every decay step and accepted message), `resources.jsonl` (every file exposed by `read_file`);
- `agent_<i>.jsonl` (every model response, tool call and result, compaction and no-call row) and
  `agent_<i>.mini.json` (mini-swe-agent's own trajectory file);
- `gate.jsonl` (one row per model request);
- `result.json`: each agent's status, actions and calls, token accounting, gate summary, cleanup or export errors, and
  `complete`;
- `official/agent_<i>/<task>/submission.tar.gz`, one per agent (default mode), or with `--shared-work`
  `official/shared/<task>/submission.tar.gz` (and with `--private-work` also `official/private/agent_<i>/...`);
- after `score.py`: `score.json` and each submission's official `<task>.eval.json`.

[results/README.md](results/README.md) documents each file and field, using our runs as the example. Two files there
(`step_stats.json`, `proxy_status.json`) come from our own batch tooling and metering proxy, not from `run.py`.

## Results

Our 4-agent runs with the configuration above: one run per task on the 10 tasks, 6 hours each. Scores are from the
official ProgramBench 1.2.5 evaluation: the share of each task's listed tests that pass.

| Task | Score (%) | Cost |
|---|---|---|
| bedtools2 | 74.8 | $16.78 |
| dep-tree | 82.2 | $19.93 |
| go-critic | 76.9 | $21.21 |
| masscan | 68.6 | $14.95 |
| svgbob | 60.6 | $17.27 |
| tui-journal | 89.7 | $19.86 |
| eva | 93.6 | $9.15 |
| lnav | 33.6 | $18.45 |
| solar | 58.0 | $18.14 |
| csview | 99.7 | $10.81 |
| **Mean, all 10** | **73.8** | **$16.65** |
| **Mean, 4 dev tasks** (the first 4 rows) | **75.6** | **$18.22** |

Cost is the model's list price per run (all 4 agents). The score is that of the team's one submission, not
best-of-4. One seed per task.

Each task's directory in [`results/`](results/README.md) holds:

- the team's submission and its official per-test evaluation;
- every agent's full trajectory: every model call, tool call and result, and compaction summary. The model's reasoning
  is not readable: OpenAI's encrypted reasoning is removed and no reasoning summaries were requested;
- the shared datastore;
- the prompt and the exact settings.

[results/README.md](results/README.md) covers:

- every file and field, with a short script to read a trajectory;
- special cases in individual runs (eva, csview);
- which version of the code produced the runs;
- how much agent time went to waiting. About 44% of agent-hours went to retrying model responses that the API
  truncated before any tool call, so these scores are likely a lower bound for this configuration.

## Security model of the containers

Agent containers have no network (`--network=none`), no host mounts (only named Docker volumes with
`--shared-work` / `--private-work`), no API key and no Docker socket. They run as a non-root UID (10001) with all
capabilities dropped, `no-new-privileges`, a PID limit and per-container CPU and memory limits. The reference
executable is root-owned and execute-only, so agents can run it but not read it. The OpenAI key and all API calls
stay in the host process; API error details are logged only as selected fields, with keys redacted. Images are never
pulled at run time.

## Tests

```bash
python3 -m unittest discover -s tests          # or .venv/bin/python, to include the mini-swe-agent tests
bash -n docker/build_image.sh
```

The unit tests need no Docker, network or API key. Tests that drive the real mini-swe-agent loop (mocked model and
containers) are skipped unless `mini-swe-agent==2.4.6` is installed; the rest (datastore, ranking and decay, prompts
and tools, CLI validation, the model-call gate, budgets, the packer, scoring aggregation) runs with the standard
library only. `tests/test_results.py` checks that this code reproduces the prompt and tools of every run in
`results/`. On a Docker host with a built image, `tests/integration_docker.py --out runs/integration` runs one real
agent container with scripted model responses (no API calls). Real paid API compatibility is checked by the smoke run.

## Repository layout

| Path | What it is |
|---|---|
| `run.py` | Entry point: one ScaleMAS run on one task |
| `score.py` | Official scoring of a run directory |
| `scalemas/` | The datastore (`store.py`), prompts and tools (`prompts.py`, `task_text.py`, `datastore_prompt_c4.txt`, `agensh_programbench/`), mini-swe-agent adapters (`mini.py`), containers / API client / budgets / gate (`runtime.py`), submission packer (`pack_ws.py`), scoring wrapper (`pb_score.py`) |
| `docker/` | Agent image recipe (`Dockerfile`) and `build_image.sh` |
| `tasks/eval10.txt` | The 10 ProgramBench tasks we ran on, with their groups |
| `docs/prompts/` | The rendered prompt for each flag combination, with every change explained |
| `tests/` | Unit tests and a Docker integration check |
| `results/` | Scores, submissions and trajectories of our runs ([README](results/README.md)) |

## License, third-party material and citation

The code is under the [MIT License](LICENSE). [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) covers:

- the vendored Agensh ProgramBench prompt text (MIT, Microsoft);
- the paper's Appendix C.4 prompt, quoted in `scalemas/datastore_prompt_c4.txt`;
- the prompt sentences and mechanisms of `--nostop`, `--shared-work`, `--private-work` and `--compact`, which follow
  s3 (arXiv 2611.08615);
- the quoted ProgramBench task text;
- the dependencies (mini-swe-agent and tiktoken via pip, ProgramBench via uvx).

If you use this code, please cite the ScaleMAS paper,
[arXiv:2610.16120](https://arxiv.org/abs/2610.16120), and make clear that you used this unofficial reproduction.
