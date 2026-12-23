# Third-party notices

This repository's own code is under the MIT License (see `LICENSE`). It also contains or uses the following
third-party material.

## Agensh ProgramBench prompt text (vendored)

`scalemas/agensh_programbench/objective.txt` and `scalemas/agensh_programbench/delivery.txt` are copied unchanged from
[microsoft/Agensh](https://github.com/microsoft/Agensh) at commit `2dae4e14a653da48549fd9aa093f834841475d6c`, path
`tasks/programbench/prompts/`. `scalemas/task_text.py` applies a few documented text substitutions when it renders them
into the agent prompt (`AGENSH_SUBSTITUTIONS`); the files themselves are unmodified (their sha256 sums are in
`scalemas/agensh_programbench/SOURCE` and checked by the tests).

License of that material:

```
MIT License

Copyright (c) Microsoft Corporation.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ScaleMAS paper, Appendix C.4 datastore prompt (quoted)

`scalemas/datastore_prompt_c4.txt` is the datastore prompt of Appendix C.4 of *Scaling Multi-Agent Intelligence with
Substrate-Centric Coordination* ([arXiv:2610.16120](https://arxiv.org/abs/2610.16120)), quoted verbatim (decoded from
the listing in the paper's HTML version; the code checks its sha256 at load). It is used only with `--paper-prompt`,
so that this reproduction can give the agents the paper's own coordination prompt. All rights to that text remain with
the paper's authors; this repository is not affiliated with them.

## s3: no-stop, shared-workspace and compaction texts (followed)

The opt-in flags `--nostop`, `--shared-work`, `--private-work` and `--compact` follow the corresponding mechanisms of
s3 (*Simple Scaling of Swarms*, [arXiv:2611.08615](https://arxiv.org/abs/2611.08615)). The prompt sentences they add
are taken from s3's wording:

- the no-stop rule (`NOSTOP_RULE`);
- the shared-workspace facts (`SHARED_FACT_SENTENCES`);
- the private-workspace sentences;
- the compaction summary request and prefix (`scalemas/prompts.py`, `scalemas/mini.py`).

Each is listed in [docs/prompts/](docs/prompts/). They are used only with those flags; the default mode does not use
them.

## ProgramBench task text (quoted)

`PB_RULES` in `scalemas/task_text.py` is the official ProgramBench task text, quoted (with the small adaptations
described there) so that the agents receive the benchmark's own rules. ProgramBench itself (`programbench==1.2.5`,
its task images and test data) is not included; it is fetched from its official distribution when you build images
and score runs. See the ProgramBench project for its license.

## Dependencies (not vendored)

- [mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent) `2.4.6` (MIT License), installed with
  `pip install -r requirements.txt`. Each agent runs its unmodified `DefaultAgent` loop.
- [tiktoken](https://github.com/openai/tiktoken) `0.12.0` (MIT License), installed with `pip install -r requirements.txt`.
- [ProgramBench](https://pypi.org/project/programbench/) `1.2.5`, run with `uvx` for image blobs and official scoring.
