"""Append-only substrate. All operations execute on the runner's event-loop thread.

Group step = one dispatched tool action, including rejected actions. Decay happens
before the action, then accepted citations get their boost. This ordering and the
BM25 tokenizer/positive IDF variant are explicit reproduction choices.
"""
import json
import math
import re
from collections import Counter


class Store:
    def __init__(self, count_tokens, *, k=8, alpha=.3, gamma=.98,
                 message_tokens=1024, citation_weight=True, journal=None):
        self.count_tokens = count_tokens
        self.k, self.alpha, self.gamma = k, alpha, gamma
        self.message_tokens = message_tokens
        self.citation_weight = citation_weight
        self.messages, self.weights, self.terms = [], [], []
        self.step = 0
        self.journal = journal

    def tick(self):
        self.step += 1
        self.weights = [w * self.gamma for w in self.weights]
        self._log({'event': 'step', 'step': self.step})

    def _log(self, row):
        if self.journal:
            with self.journal.open('a') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')

    def index(self, address):
        if not isinstance(address, str) or not re.fullmatch(r'Message(0|[1-9][0-9]*)', address):
            raise ValueError('Invalid message address: %r' % address)
        i = int(address[7:])
        if i >= len(self.messages):
            raise ValueError('Unknown reference: ' + address)
        return i

    def publish(self, sub_task, artifact, rationale, refs, resources=()):
        for value in (sub_task, artifact, rationale):
            if not isinstance(value, str) or not value.strip():
                raise ValueError('sub_task, artifact and rationale must be nonempty strings')
        if self.count_tokens(sub_task + '\n' + artifact) > self.message_tokens:
            raise ValueError('sub_task + artifact exceed %d tokens' % self.message_tokens)
        # The paper asks for a short rationale but gives no numeric cap. This
        # adapter caps it separately to keep read sizes bounded.
        if self.count_tokens(rationale) > 256:
            raise ValueError('rationale exceeds adapter limit of 256 tokens')
        if not isinstance(refs, list) or len(refs) > 32 or any(not isinstance(r, str) for r in refs):
            raise ValueError('refs must be a list of at most 32 addresses')
        refs = list(dict.fromkeys(refs))
        cited = []
        for ref in refs:
            if ref.startswith('Message'):
                cited.append(self.index(ref))
            elif ref not in resources:
                raise ValueError('Unknown resource reference: ' + ref)
            # Mechanical check; semantic truth of the contribution is not judged.
            if not re.search(r'(?<!\w)' + re.escape(ref) + r'(?!\w)\s*\S+', rationale):
                raise ValueError('rationale must name and explain reference: ' + ref)
        address = 'Message%d' % len(self.messages)
        message = dict(id=address, sub_task=sub_task, artifact=artifact,
                       rationale=rationale, refs=refs)
        self.messages.append(message)
        self.weights.append(0.)
        self.terms.append(Counter(self.tokenize(sub_task + ' ' + artifact + ' ' + rationale)))
        for i in cited:
            self.weights[i] += self.alpha * (1 - self.weights[i])
        self._log({'event': 'publish', 'step': self.step, 'message': message})
        return {'id': address}

    @staticmethod
    def tokenize(text):
        return re.findall(r'\w+', text.casefold())

    def view(self, i):
        # Addresses only: recursively expanding references would violate k.
        return {**self.messages[i], 'refs': list(self.messages[i]['refs']),
                'referenced_by': [m['id'] for m in self.messages
                                  if self.messages[i]['id'] in m['refs']][-8:][::-1]}

    def visit(self, message_ids):
        if not isinstance(message_ids, list) or len(message_ids) > self.k:
            raise ValueError('visit accepts at most %d addresses' % self.k)
        indices = [self.index(m) for m in message_ids]
        return [self.view(i) for i in indices]

    def search(self, query):
        if not isinstance(query, str):
            raise ValueError('query must be a string')
        if not self.messages:
            return []
        terms = set(self.tokenize(query))
        n = len(self.terms)
        avg = sum(sum(t.values()) for t in self.terms) / n
        scores = [0.] * n
        for term in terms:
            df = sum(term in t for t in self.terms)
            idf = math.log(1 + (n - df + .5) / (df + .5))
            for i, counts in enumerate(self.terms):
                tf = counts[term]
                if tf:
                    scores[i] += idf * tf * 2.5 / (tf + 1.5 * (.25 + .75 * sum(counts.values()) / avg))
        maximum = max(scores)
        if maximum <= 0:
            return []
        ranked = sorted((i for i, s in enumerate(scores) if s > 0),
                        key=lambda i: (-(scores[i] / maximum +
                                         (self.weights[i] if self.citation_weight else 0)), i))
        return [self.view(i) for i in ranked[:self.k]]
