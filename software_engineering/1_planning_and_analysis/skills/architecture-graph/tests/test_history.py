import os
import subprocess
import tempfile
import unittest

import helpers
from archgraph import history
from archgraph.config import DEFAULT_FIX_EXCLUDE_REGEX, DEFAULT_FIX_REGEX
import re


def git(repo, *args):
    subprocess.run(["git"] + list(args), cwd=repo, check=True, env=helpers.GIT_ENV, capture_output=True)


def write(repo, path, text):
    with open(os.path.join(repo, path), "w") as fh:
        fh.write(text)


BODY = "".join("int line_%d = %d;\n" % (i, i) for i in range(40))


class TestFollow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="archgraph-hist-")
        r = cls.repo = cls.tmp
        git(r, "init", "-q")
        write(r, "a.cpp", BODY)
        write(r, "c.cpp", BODY.replace("int", "long"))
        git(r, "add", "-A"); git(r, "commit", "-q", "-m", "add a and c")
        write(r, "a.cpp", BODY + "int extra = 1;\n")
        git(r, "commit", "-qam", "Fix crash in a")
        # copy a.cpp to b.cpp in a commit that also touches a.cpp (git's default copy detection)
        write(r, "b.cpp", BODY + "int extra = 1;\nint b_only = 2;\n")
        write(r, "a.cpp", BODY + "int extra = 2;\n")
        git(r, "add", "-A"); git(r, "commit", "-q", "-m", "copy a into b")
        git(r, "mv", "c.cpp", "d.cpp"); git(r, "commit", "-q", "-m", "rename c to d")
        write(r, "d.cpp", BODY.replace("int", "long") + "long more = 3;\n")
        git(r, "commit", "-qam", "fixed-size buffers in d")
        write(r, "a.cpp", BODY + "int extra = 3;\n")
        git(r, "commit", "-qam", "Fixed R build")
        cls.h = history.collect(r, ["a.cpp", "b.cpp", "d.cpp"])

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_copy_stops_history(self):
        files = self.h["files"]
        self.assertEqual(files["a.cpp"]["commits"], 4)
        self.assertEqual(files["b.cpp"]["commits"], 1)
        self.assertEqual(files["b.cpp"]["fixes"], 0)
        self.assertEqual(self.h["copied_from"]["b.cpp"]["from"], "a.cpp")

    def test_rename_is_followed(self):
        self.assertEqual(self.h["files"]["d.cpp"]["commits"], 3)
        self.assertNotIn("d.cpp", self.h["copied_from"])

    def test_fix_regex(self):
        self.assertEqual(self.h["files"]["a.cpp"]["fixes"], 1)
        self.assertEqual(self.h["files"]["d.cpp"]["fixes"], 0)  # "fixed-size" is not a fix
        rx = re.compile(DEFAULT_FIX_REGEX, re.I)
        for t in ("Fix crash", "Fixes #3", "bugfix: nulls", "fixed null handling", "segfault on empty input"):
            self.assertTrue(rx.search(t), t)
        for t in ("fixed sized buffer", "fixedsizebuffer", "PathFixer cleanup", "path fixing", "debug log"):
            self.assertFalse(rx.search(t), t)

    def test_fix_exclusion(self):
        a = self.h["files"]["a.cpp"]
        self.assertEqual((a["fixes"], a["fixes_excluded"]), (1, 1))  # "Fixed R build" is not a defect
        self.assertTrue(self.h["fix_exclude_regex"])
        h = history.collect(self.repo, ["a.cpp"], fix_exclude_regex="")
        self.assertEqual((h["files"]["a.cpp"]["fixes"], h["files"]["a.cpp"]["fixes_excluded"]), (2, 0))
        rx = re.compile(DEFAULT_FIX_EXCLUDE_REGEX, re.I)
        for t in ("Fix build", "[ci] Fixed warnings.", "fix clang formatting", "Fix typo", "Fix lint", "Fix CI",
                  "Fix docs", "fixed compilation on gcc", "More build fixes.", "Fix wheel building"):
            self.assertTrue(rx.search(t), t)
        for t in ("Fix crash on empty table", "fix null handling in build_index()", "Fixed wrong offsets",
                  "bugfix: nulls", "Fixed query builder"):
            self.assertFalse(rx.search(t), t)

    def test_commit_sets(self):
        cs = self.h["commit_sets"]
        # only commits touching 2-15 in-scope files: "add a and c" (a, d via rename) and "copy a into b"
        self.assertEqual(len(cs["commits"]), 2)
        self.assertEqual([cs["files"][i] for i in cs["commits"][0][3]], ["a.cpp", "b.cpp"])
        self.assertEqual(cs["commits"][0][2], "copy a into b")


class TestSharedDependency(unittest.TestCase):
    """Siblings that change with their common interface are not hidden coupling."""

    @classmethod
    def setUpClass(cls):
        from archgraph import analyze, config, extract
        cls.tmp = tempfile.mkdtemp(prefix="archgraph-shared-")
        r = cls.tmp
        git(r, "init", "-q")
        os.makedirs(os.path.join(r, "include", "lib"))
        files = {
            "include/lib/iface.h": "#pragma once\nstruct IProcessor { virtual void run() = 0; };\n",
            "include/lib/impl_a.h": '#pragma once\n#include "lib/iface.h"\nstruct ImplA : IProcessor { void run() {} };\n',
            "include/lib/impl_b.h": '#pragma once\n#include "lib/iface.h"\nstruct ImplB : IProcessor { void run() {} };\n',
            "include/lib/left.h": "#pragma once\nstruct LeftThing { int v; };\n",
            "include/lib/right.h": "#pragma once\nstruct RightThing { int v; };\n",
        }
        for p, t in files.items():
            write(r, p, t)
        git(r, "add", "-A"); git(r, "commit", "-q", "-m", "initial")
        for i in range(6):
            for p in ("include/lib/iface.h", "include/lib/impl_a.h", "include/lib/impl_b.h"):
                write(r, p, files[p] + "// v%d\n" % i)
            git(r, "commit", "-qam", "change interface %d" % i)
            for p in ("include/lib/left.h", "include/lib/right.h"):
                write(r, p, files[p] + "// v%d\n" % i)
            git(r, "commit", "-qam", "lock-step %d" % i)
        cfg = config.load(r)
        g = extract.run(r, ["."], cfg)
        g.history = history.collect(r, [n.id for n in g.nodes if n.role == "prod"])
        cls.a = analyze.run(g, cfg)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def link(self, x, y):
        return {(a, b): l for a, b, _, l in self.a["cochange"]}[(x, y)]

    def test_tags(self):
        self.assertEqual(self.link("include/lib/impl_a.h", "include/lib/impl_b.h"), "shared-dependency")
        self.assertEqual(self.a["cochange_shared"]["include/lib/impl_a.h|include/lib/impl_b.h"][0],
                         ["include/lib/iface.h", 7, 7])  # 6 changes + the initial commit
        self.assertEqual(self.link("include/lib/left.h", "include/lib/right.h"), "none")

    def test_hidden_findings_carry_all_shared_commits(self):
        hidden = [f for f in self.a["findings"] if f["type"] == "hidden-coupling"]
        self.assertEqual([f["nodes"] for f in hidden], [["include/lib/left.h", "include/lib/right.h"]])
        commits = hidden[0]["evidence"][0]["commits"]
        self.assertEqual(len(commits), hidden[0]["metrics"]["support"])
        self.assertEqual(commits[0][2], "lock-step 5")  # newest first


if __name__ == "__main__":
    unittest.main()
