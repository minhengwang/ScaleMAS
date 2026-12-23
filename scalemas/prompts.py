"""The agent prompt and tool definitions.

The prompt has three parts, joined by blank lines:

1. The coordination text: by default a paraphrase of the paper's Appendix C.4 datastore prompt (``PROTOCOL``); with
   ``--paper-prompt`` the C.4 text verbatim (datastore_prompt_c4.txt) followed by ``PAPER_LIMITS``; arm ``nocomm``
   replaces it with one sentence.
2. The ProgramBench text (scalemas/task_text.py): the official task text, then Agensh's objective and delivery texts.
   The only change made here is ``NOSTOP_SUBSTITUTIONS`` (``--nostop``).
3. A final paragraph of facts about this harness: what is submitted, the limits, the shell and read_file tools.

``--nostop``, ``--shared-work`` and ``--private-work`` are opt-in and off by default. Off, the prompt and tools are
exactly the paper-faithful ones (docs/prompts/default.md). Each flag adds only statements of fact about the mechanism
it switches on, and replaces or removes only the statements that become false. docs/prompts/ lists every change.
"""
import hashlib
from pathlib import Path

from .task_text import task_parts

# Under --nostop: Agensh's iron rule 1 says the team "finishes itself" with "no external input", which contradicts
# NOSTOP_RULE (keep working until the deadline). Only these words go; the rest of the rule stays.
NOSTOP_SUBSTITUTIONS = [
    ('breaks down work itself, decides itself, and finishes itself. There is no external input;',
     'breaks down work itself, and decides itself;', 1),
]


def substitute(parts, substitutions):
    """Each (old, new, count): old must occur exactly count times across parts, else ValueError (never a no-op)."""
    for old, new, count in substitutions:
        found = sum(part.count(old) for part in parts)
        if found != count:
            raise ValueError('%r occurs %d times, not %d' % (old, found, count))
        parts = [part.replace(old, new) for part in parts]
    return parts


def pb_text(nostop=False):
    """The ProgramBench part of the prompt (task_text.task_parts), adapted only where a fact differs."""
    parts = task_parts()
    if nostop:
        parts = substitute(parts, NOSTOP_SUBSTITUTIONS)
    return parts


PROTOCOL = """Coordinate through the persistent datastore, not through named peers.
There are no assigned roles or coordinator. All agents solve the same task in
independent workspaces. Only published messages cross workspace boundaries.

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
You cannot read peers' code directly: publish reusable code in bounded messages.
Finish with a plain final response once your workspace is ready for submission.
"""


# --nostop: the one sentence that states the rule, in the words s3 (arXiv 2611.08615) uses for the same mechanism.
# {N}: the run's minutes (wall / 60).
NOSTOP_RULE = ('You must keep working for the full {N} minutes, until the deadline; you cannot end your turn or stop '
               'before then.')
# --shared-work: four sentences of facts, in s3's words. {N}: the run's number of agents. Each rests on run.py
# --shared-work: one Docker volume mounted as /work in every agent's container, filled once from the image's /work
# (one git repository, one commit); per-agent containers, homes and processes; the run exports one submission, the
# volume when the run ends (all agent containers stopped first).
SHARED_FACT_SENTENCES = (
    "All {N} agents of the team read and write the same /work at the same time: a file one agent writes or deletes "
    "there is at once what the others see, and a write can overwrite a teammate's change.",
    "/work holds one git repository shared by all agents (one .git: one index, one working tree, one checked-out "
    "branch), and git commands run at the same time can fail on its lock (e.g. .git/index.lock).",
    "Build outputs and any other files created under /work are shared too; everything outside /work (each agent's "
    "container, home directory, processes and files) is its own.",
    "When the run ends, the team submits one repository: the shared /work as it is then.",
)
SHARED_SCORE = 'Evaluation reports the score of that one submission.'
# --private-work (only with --shared-work): each agent also has its own /mywork. One sentence is added right after the
# "everything outside /work ... is its own" sentence (which already states the container), and the submission sentence
# gets one clause; nothing else changes. Each rests on run.py --private-work: one Docker volume per agent, filled from
# the image's /work (as the shared volume) before any agent container starts, mounted as /mywork in that agent's
# container only; the run's one submission is still the shared volume.
PRIVATE_FACT_SENTENCE = ('Each agent also has its own workspace, /mywork: only that agent can see it, and it starts as a '
                         'copy of the same starting repository as /work (same files and git history).')
PRIVATE_SUBMISSION = ('When the run ends, the team submits one repository: the shared /work as it is then.',
                      'When the run ends, the team submits one repository: the shared /work as it is then; /mywork is '
                      'not part of the submission.')
# PROTOCOL statements that are false with a shared /work or with --nostop: (old, new) replacements, each must occur once.
PROTOCOL_SHARED = [
    ('All agents solve the same task in\nindependent workspaces. Only published messages cross workspace boundaries.',
     'All agents solve the same task in\none shared /work.'),
    ("You cannot read peers' code directly: publish reusable code in bounded messages.\n", ''),
    ('Finish with a plain final response once your workspace is ready for submission.',
     'Finish with a plain final response once /work is ready for submission.'),
]
PROTOCOL_NOSTOP_CUT = 'Finish with a plain final response once your workspace is ready for submission.\n'
INDEPENDENT_SUBMISSION = ('Each agent submits its own workspace. Evaluation reports each score and the best of N; '
                          'there is no shared main branch.')
SHELL_PRIVATE = 'Run a shell command in your private /work; 60s timeout.'
SHELL_SHARED = 'Run a shell command in the shared /work; 60s timeout.'


# --paper-prompt: the paper's Appendix C.4 datastore prompt, verbatim (datastore_prompt_c4.txt, decoded from the base64
# listing in the paper's HTML, byte-identical; checked against PAPER_PROMPT_SHA256 at load), instead of the paraphrased
# PROTOCOL; followed by PAPER_LIMITS, the mechanical limits the harness enforces that C.4 does not state (facts only).
PAPER_PROMPT_SHA256 = 'ff4885ed2fc613d3acdb771a5f3873acdd129f3b22b54e6f015efed59308b007'
PAPER_LIMITS = ('search_datastore and visit_messages return at most 8 messages each. A publication allows 1024 tokens '
                'across sub_task and artifact, 256 rationale tokens, and 32 references.')


def paper_prompt_text():
    data = (Path(__file__).resolve().parent / 'datastore_prompt_c4.txt').read_bytes()
    if hashlib.sha256(data).hexdigest() != PAPER_PROMPT_SHA256:
        raise ValueError('datastore_prompt_c4.txt is not the verified Appendix C.4 text')
    return data.decode('utf-8')


def minutes(wall):
    return '%g' % (wall / 60)


def protocol(nostop=False, shared_work=False):
    text = PROTOCOL
    if nostop:
        if text.count(PROTOCOL_NOSTOP_CUT) != 1:
            raise ValueError('PROTOCOL has no single %r' % PROTOCOL_NOSTOP_CUT)
        text = text.replace(PROTOCOL_NOSTOP_CUT, '')
    if shared_work:
        for old, new in PROTOCOL_SHARED:
            if nostop and old.startswith('Finish with'):
                continue
            if text.count(old) != 1:
                raise ValueError('PROTOCOL has no single %r' % old)
            text = text.replace(old, new)
    return text


def shared_facts(agents, private_work=False):
    """The --shared-work paragraph (N = agents); --private-work adds the /mywork sentence and clause."""
    sentences = [s.format(N=agents) for s in SHARED_FACT_SENTENCES]
    if private_work:
        old, new = PRIVATE_SUBMISSION
        if sentences.count(old) != 1:
            raise ValueError('no single %r' % old)
        at = sentences.index(old)
        sentences[at] = new
        sentences.insert(at, PRIVATE_FACT_SENTENCE)
    return ' '.join(sentences)


def prompt(arm, actions, wall, nostop=False, shared_work=False, agents=None, paper_prompt=False, private_work=False):
    if shared_work and (arm == 'nocomm' or not agents):
        raise ValueError('shared_work needs a communication arm and the number of agents')
    if private_work and not shared_work:
        raise ValueError('private_work needs shared_work')
    if arm == 'nocomm':
        coordination = 'Solve this task independently; no communication tools are available.'
    elif paper_prompt:
        coordination = paper_prompt_text() + '\n\n' + PAPER_LIMITS
    else:
        coordination = protocol(nostop, shared_work)
    submission = (shared_facts(agents, private_work) + ' ' + SHARED_SCORE if shared_work
                  else INDEPENDENT_SUBMISSION)
    limits = ('The run wall limit is %g seconds. ' % wall + NOSTOP_RULE.format(N=minutes(wall)) if nostop else
              'Your action limit is %d; the run wall limit is %g seconds. '
              'Every tool call, including a rejected call, consumes an action.' % (actions, wall))
    # The empty part puts two blank lines before the final paragraph. It is part of the prompt the runs in results/
    # received, so it stays.
    return '\n\n'.join([coordination, *pb_text(nostop), '',
        submission + ' ' + limits + ' '
        'Use shell for commands (60 seconds maximum each). read_file exposes a file and '
        'a content-addressed resource reference. No internet is available inside the workspace.'])


def prompt_for(a):
    """The agent prompt of run.py arguments ``a`` (every flag)."""
    return prompt(a.arm, a.actions, a.wall, a.nostop, a.shared_work, a.agents, a.paper_prompt,
                  getattr(a, 'private_work', False))


def task_line(a):
    """The first user message (mini-swe-agent's instance template): the task's name and /work."""
    return 'Solve the ProgramBench task ' + a.task + ' in /work.'


def function(name, description, properties):
    return dict(type='function', name=name, description=description, strict=True,
                parameters=dict(type='object', properties=properties,
                                required=list(properties), additionalProperties=False))


STRING = {'type': 'string'}
STRINGS = {'type': 'array', 'items': STRING}


def tools(arm, shared_work=False):
    result = [function('shell', SHELL_SHARED if shared_work else SHELL_PRIVATE, {'command': STRING}),
              function('read_file', 'Read up to 16000 characters of a /work file; returns an immutable resource ID.',
                       {'path': STRING, 'offset': {'type': 'integer', 'minimum': 0}})]
    if arm != 'nocomm':
        result += [function('publish_message', 'Publish completed intermediate work and justified references.',
                            dict(sub_task=STRING, artifact=STRING, rationale=STRING, refs=STRINGS)),
                   function('search_datastore', 'Search shared work by content; returns at most eight messages.', {'query': STRING}),
                   function('visit_messages', 'Read up to eight known message addresses.', {'message_ids': STRINGS})]
    return result
