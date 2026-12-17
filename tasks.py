"""Project commands: python tasks.py [test|lint|weblint|secrets|eval|demo|check]."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
SECRET_PATTERNS = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{30,}|gsk_[A-Za-z0-9]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)


def run(*args: str) -> int:
    return subprocess.call([sys.executable, "-m", *args], cwd=ROOT)


def secrets() -> int:
    """Scan tracked and staged files. Prints locations, never matched values."""
    out = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode()
    bad = []
    for name in filter(None, out.split("\0")):
        path = ROOT / name
        env_file = path.name.startswith(".env") and path.name != ".env.example"
        if env_file or (
            path.is_file() and SECRET_PATTERNS.search(path.read_text("utf-8", "ignore"))
        ):
            bad.append(name)
    print("Possible secrets in: " + ", ".join(bad) if bad else "Secret scan: clean")
    return int(bool(bad))


def weblint() -> int:
    """Lint the page's TypeScript with oxlint (needs `npm ci` in frontend/ once)."""
    return subprocess.call("npx oxlint src", cwd=ROOT / "frontend", shell=True)


COMMANDS = {
    "test": lambda: run("pytest", "-q"),
    "lint": lambda: run("ruff", "check", "."),
    "weblint": weblint,
    "secrets": secrets,
}
EVAL = [sys.executable, "eval/run_eval.py"]


def main() -> int:
    name = sys.argv[1] if len(sys.argv) > 1 else "check"
    if name == "check":
        return max(command() for command in COMMANDS.values())
    if name == "eval":
        return subprocess.call(EVAL, cwd=ROOT)
    if name == "demo":
        return subprocess.call([sys.executable, "e2e/demo_check.py"], cwd=ROOT)
    if name not in COMMANDS:
        print(__doc__)
        return 2
    return COMMANDS[name]()


if __name__ == "__main__":
    sys.exit(main())
