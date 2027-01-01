import os

import nox


@nox.session(python=["3.11", "3.12", "3.13", "3.14", "3.15"], venv_backend="uv")
def tests(session):
    session.install("pytest", "pytest-xdist")
    paths = session.posargs or ["reference/scripts/tests", "claude/hooks/tests", "claude/tests"]
    workers = ["-n", "auto"] if os.environ.get("CI") else []  # locally, the sessions themselves run in parallel
    session.run("pytest", "-q", "-p", "no:cacheprovider", *workers, *paths)
