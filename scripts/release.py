"""Check that a release may start, and print its version.

python scripts/release.py release v0.2.0       # a tag, for PyPI
python scripts/release.py rehearsal 0.2.0rc1   # a version, for TestPyPI
"""

import re
import subprocess
import sys
import tomllib
from pathlib import Path


def main() -> int:
    kind, value = sys.argv[1:]
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    version: str = project["project"]["version"]
    if kind == "rehearsal":
        if not re.fullmatch(re.escape(version) + r"rc[1-9][0-9]*", value):
            return stop(f"{value!r} is not a rehearsal of {version}, like {version}rc1")
        print(value)
        return 0
    if kind != "release":
        return stop(f"{kind!r} is not 'release' or 'rehearsal'")
    if value != f"v{version}":
        return stop(f"the tag {value!r} does not match the version {version}")
    if git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/main"):
        return stop("cannot read main")
    if git("merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD"):
        return stop("the tagged commit is not on main")
    print(version)
    return 0


def git(*arguments: str) -> int:
    return subprocess.run(["git", *arguments], check=False).returncode


def stop(reason: str) -> int:
    print(f"Release stopped: {reason}.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
