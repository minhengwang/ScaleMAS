"""scalemas/pack_ws.py, the submission packer, run locally on a temporary git repository (needs git; no Docker)."""
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

PACKER = ROOT / 'scalemas' / 'pack_ws.py'
TASK = 'org__repo.abc'


class PackTests(unittest.TestCase):
    def pack(self, work, out):
        done = subprocess.run([sys.executable, str(PACKER), str(work), str(out), TASK], capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return tarfile.open(out / TASK / 'submission.tar.gz')

    def test_git_listed_files_modes_and_determinism(self):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        with tempfile.TemporaryDirectory() as d:
            w = Path(d) / 'w'
            w.mkdir()
            subprocess.run(['git', 'init', '-q', str(w)], check=True, env=env)
            (w / 'compile.sh').write_text('#!/bin/sh\n')
            (w / 'compile.sh').chmod(0o755)
            (w / 'src.c').write_text('int main(){}\n')
            (w / '.gitignore').write_text('build/\nexecutable\n')
            (w / 'build').mkdir()
            (w / 'build' / 'x.o').write_text('obj')
            (w / 'executable').write_text('binary')
            with self.pack(w, Path(d) / 'a') as tar:
                self.assertEqual(tar.getnames(), ['.gitignore', 'compile.sh', 'src.c'])
                self.assertEqual(tar.getmember('compile.sh').mode, 0o755)
                self.assertTrue(all(m.uid == 0 and m.mtime == 0 for m in tar.getmembers()))
            self.pack(w, Path(d) / 'b').close()
            self.assertEqual((Path(d) / 'a' / TASK / 'submission.tar.gz').read_bytes(),
                             (Path(d) / 'b' / TASK / 'submission.tar.gz').read_bytes())
            self.assertEqual(sorted(p.name for p in (Path(d) / 'a').iterdir()), sorted(['.pack_tmp', 'pack.json', TASK]))

    def test_without_git_every_file_but_dot_git(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d) / 'w'
            (w / '.git').mkdir(parents=True)
            (w / '.git' / 'HEAD').write_text('broken')
            (w / 'main.py').write_text('print(1)\n')
            with self.pack(w, Path(d) / 'o') as tar:
                self.assertEqual(tar.getnames(), ['main.py'])


if __name__ == '__main__':
    unittest.main()
