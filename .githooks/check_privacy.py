"""Block ignored paths even after a forced add or an intermediate commit."""

import subprocess
import sys
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


def check_paths(paths):
    # Keep names NUL-delimited and never print private filenames.
    result = subprocess.run(
        ["git", "-c", "core.ignoreCase=true", "check-ignore", "--no-index", "-z", "--stdin"],
        input=paths, stdout=subprocess.PIPE,
    )
    if result.returncode == 0:
        sys.exit("Privacy check blocked ignored files. Inspect the index or outgoing history locally.")
    if result.returncode != 1:
        sys.exit("Privacy check failed to evaluate Git ignore rules.")


def check_push():
    checked = set()
    for line in sys.stdin.buffer:
        _, local, _, remote = line.decode("utf-8", "surrogateescape").split()
        if not local.strip("0"):  # Deleting a ref sends no content.
            continue
        # Reject direct blob and tree refs that have no commit history to inspect.
        git("rev-parse", "--verify", local + "^{commit}")
        # A new ref has no trusted base. Include all its ancestors.
        revision = local if not remote.strip("0") else f"{remote}..{local}"
        for commit in git("rev-list", revision).splitlines():
            if commit not in checked:
                check_paths(git("ls-tree", "-rz", "--name-only", commit.decode("ascii")))
                checked.add(commit)


if __name__ == "__main__":
    if not Path(".gitignore").is_file():
        sys.exit("Privacy check requires the project .gitignore.")
    if sys.argv[1:] == ["index"]:
        check_paths(git("ls-files", "-z", "--cached"))
    elif sys.argv[1:] == ["push"]:
        check_push()
    else:
        sys.exit("Specify index or push.")
