"""Test helpers: put scripts/ on sys.path and materialise fixtures as throwaway git repos."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
FIXTURES = os.path.join(HERE, "fixtures")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
               GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")


def fixture_repo(name):
    """Copy fixtures/<name> to a temp dir, commit it, and return the path (caller removes it)."""
    tmp = tempfile.mkdtemp(prefix="archgraph-%s-" % name)
    repo = os.path.join(tmp, name)
    shutil.copytree(os.path.join(FIXTURES, name), repo, ignore=shutil.ignore_patterns("expected.json"))
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "initial"]):
        subprocess.run(cmd, cwd=repo, check=True, env=GIT_ENV)
    return repo


def cleanup(repo):
    shutil.rmtree(os.path.dirname(repo), ignore_errors=True)
