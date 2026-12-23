#!/usr/bin/env python3
"""Compare two commits, pick the better one, rebase it onto main."""
import json, os, shutil, statistics, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEVOPS = Path(__file__).resolve().parent
ROOT = DEVOPS.parent
CFG = json.loads((DEVOPS / "config.json").read_text())
WORK = ROOT.parent / (ROOT.name + "_pipeline")
STATE = WORK / "state.json"
REPORT = ROOT / ".pipeline_report.md"
BRANCH = "auto/selected"


def git(*args, cwd=ROOT, check=True):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and p.returncode:
        sys.exit(f"git {' '.join(args)} failed:\n{p.stderr}")
    return p


def sh(command, cwd):
    command = command.format(py=f'"{sys.executable}"', devops=DEVOPS.as_posix())
    env = dict(os.environ, PYTHONPATH=str(cwd), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(command, shell=True, cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=600)


def has_remote():
    return CFG["remote"] in git("remote").stdout.split()


def latest_main():
    if has_remote():
        git("fetch", CFG["remote"])
        return f"{CFG['remote']}/{CFG['main']}"
    return CFG["main"]


def worktree(name, ref):
    path = WORK / name
    if path.exists():
        git("worktree", "remove", "--force", str(path), check=False)
        shutil.rmtree(path, ignore_errors=True)
    git("worktree", "prune")
    git("worktree", "add", "--detach", str(path), ref)
    return path


def run_checks(path):
    failures = {}
    for name, command in CFG["checks"].items():
        p = sh(command, path)
        if p.returncode:
            failures[name] = (p.stdout + p.stderr)[-1500:]
    return failures


def bench_once(path):
    p = sh(CFG["benchmark"], path)
    if p.returncode:
        sys.exit("Benchmark failed:\n" + p.stderr[-1500:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def within_limits(metrics):
    return all(v is None or metrics[k] <= v for k, v in CFG["limits"].items())


def run(ref_a, ref_b):
    main = latest_main()
    sha = {n: git("rev-parse", "--verify", r + "^{commit}").stdout.strip()
           for n, r in (("A", ref_a), ("B", ref_b))}
    base = git("merge-base", sha["A"], sha["B"]).stdout.strip()
    if base in sha.values():
        sys.exit("A and B must be separate commits, neither built on top of the other.")
    WORK.mkdir(exist_ok=True)
    paths = {n: worktree(n, s) for n, s in sha.items()}

    with ThreadPoolExecutor(2) as pool:  # A and B are checked in parallel
        failures = dict(zip(paths, pool.map(run_checks, paths.values())))
    passed = [n for n in paths if not failures[n]]

    # Benchmarks run one at a time, alternating, so neither slows the other down
    samples = {n: [] for n in passed}
    for _ in range(CFG["runs"]):
        for n in passed:
            samples[n].append(bench_once(paths[n]))
    metrics = {n: {k: statistics.median(s[k] for s in samples[n]) for k in CFG["weights"]}
               for n in passed}
    ok = [n for n in passed if within_limits(metrics[n])]

    scores = {}
    for n in ok:  # 1.0 means best on every metric
        scores[n] = sum(w * min(metrics[m][k] for m in ok) / max(metrics[n][k], 1e-9)
                        for k, w in CFG["weights"].items())

    lines = ["# Comparison report", f"Common base: `{base[:8]}`", "",
             "| | Commit | Checks | Time (ms) | Peak memory (KB) | Score |",
             "|---|---|---|---|---|---|"]
    for n in paths:
        m = metrics.get(n)
        lines.append(f"| {n} | `{sha[n][:8]}` | "
                     f"{'fail: ' + ', '.join(failures[n]) if failures[n] else 'pass'} | "
                     f"{round(m['time_ms'], 3) if m else '-'} | "
                     f"{round(m['peak_kb'], 1) if m else '-'} | "
                     f"{round(scores[n], 3) if n in scores else '-'} |")
    for n, f in failures.items():
        for check, log in f.items():
            lines += ["", f"## {n}: {check} failed", "```", log, "```"]

    ranked = sorted(scores, key=scores.get, reverse=True)
    tie = len(ranked) == 2 and scores[ranked[0]] - scores[ranked[1]] < 0.05
    if not ranked or tie:
        reason = "Too close to call, a human should choose." if tie else "No candidate qualifies."
        lines += ["", reason]
        REPORT.write_text("\n".join(lines))
        print("\n".join(lines))
        sys.exit(1)

    winner = ranked[0]
    lines += ["", f"**Winner: Function {winner}**"]
    REPORT.write_text("\n".join(lines))
    print("\n".join(lines))
    rebase(winner, sha[winner], base, main)


def rebase(winner, commit, base, main):
    target = WORK / "selected"
    if target.exists():
        git("worktree", "remove", "--force", str(target), check=False)
    git("worktree", "prune")
    git("worktree", "add", "-B", BRANCH, str(target), commit)
    STATE.write_text(json.dumps({"winner": winner}))
    p = git("rebase", "--onto", main, base, cwd=target, check=False)
    if p.returncode:
        files = git("diff", "--name-only", "--diff-filter=U", cwd=target).stdout
        print(f"\nCONFLICT. Open this folder: {target}\nFiles:\n{files}"
              "Fix them, then: git add <file> && git rebase --continue\n"
              "Then run: python devops/pipeline.py resume")
        sys.exit(2)
    validate()


def validate():
    target = WORK / "selected"
    if not STATE.exists() or not target.exists():
        sys.exit("Nothing to resume. Use 'run' first.")
    git_dir = Path(git("rev-parse", "--absolute-git-dir", cwd=target).stdout.strip())
    if (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists():
        print(f"Rebase still unfinished in {target}")
        sys.exit(2)
    if git("status", "--porcelain", cwd=target).stdout.strip():
        sys.exit(f"Uncommitted changes in {target}")
    main = latest_main()
    if git("merge-base", "--is-ancestor", main, "HEAD", cwd=target, check=False).returncode:
        sys.exit("Main has moved (or the rebase was aborted). Run 'run' again.")
    failures = run_checks(target)
    if not failures and not within_limits(bench_once(target)):
        failures = {"benchmark limits": "Result exceeds the limits in config.json"}
    if failures:
        sys.exit("Final validation failed:\n" + json.dumps(failures, indent=2))
    state = json.loads(STATE.read_text())
    state["validated"] = git("rev-parse", "HEAD", cwd=target).stdout.strip()
    STATE.write_text(json.dumps(state))
    print(f"\nFinal validation passed. Branch '{BRANCH}' is ready to publish.")


def publish():
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    head = git("rev-parse", BRANCH, check=False).stdout.strip()
    if not head or state.get("validated") != head:
        sys.exit("Branch is not validated. Run 'run' or 'resume' first.")
    if not has_remote():
        sys.exit("No remote configured, nothing to push.")
    url = git("remote", "get-url", CFG["remote"]).stdout
    options = []
    if "gitlab" in url:
        options = ["-o", "merge_request.create",
                   "-o", f"merge_request.target={CFG['main']}"]
    p = git("push", "--force-with-lease", *options, "-u", CFG["remote"], BRANCH)
    print(p.stderr)
    if "github.com" in url:
        if shutil.which("gh"):
            r = subprocess.run(["gh", "pr", "create", "--base", CFG["main"], "--head", BRANCH,
                                "--title", f"Selected Function {state['winner']}",
                                "--body-file", str(REPORT)],
                               cwd=ROOT, capture_output=True, text=True)
            print(r.stdout or r.stderr)
        else:
            print("Branch pushed. Open the pull request on GitHub (or install the gh CLI).")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "run":
        run(args[1], args[2])
    elif args == ["resume"]:
        validate()
    elif args == ["publish"]:
        publish()
    else:
        sys.exit("Usage: pipeline.py run <A> <B> | resume | publish")
