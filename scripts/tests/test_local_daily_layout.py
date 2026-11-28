"""ten-bagger-daily.sh runs from a jee1/ten_bagger checkout and from the jee1/finnaut monorepo."""

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "ops" / "local-daily" / "ten-bagger-daily.sh"

# Stands in for the Python pipeline: writes the files the real scripts would, and nothing else.
FAKE_PY = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    if [[ "$1" == -c ]]; then
      [[ "$2" == "import yfinance" ]] && exit 0
      exec python3 "$@"
    fi
    case "$1" in
      generate_daily.py) mkdir -p ../content/daily && echo '{}' > "../content/daily/$2.json" ;;
      regenerate_ledger.py)
        mkdir -p ../content/ledger ../content/exports ../content/performance
        echo '{}' > ../content/performance/summary.json
        for m in KR US; do echo "{\\"asOfDate\\": \\"$3\\"}" > "../content/ledger/$m.json"; done
        echo '{}' > ../content/exports/tenbagger-picks-kr.json ;;
      edge_baseline.py)
        [[ -n "$EDGE_FAIL" ]] && { echo broken > ../content/edge-baseline/2026-11-20.json; exit 1; }
        mkdir -p ../content/edge-baseline && echo '{}' > "../content/edge-baseline/$3.json" ;;
    esac
    """
)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def env(tmp_path: Path) -> dict:
    fake = tmp_path / "fake-python"
    fake.write_text(FAKE_PY)
    fake.chmod(0o755)
    # An exported TEN_BAGGER_FORCE or TEN_BAGGER_AS_OF would change what the script does.
    base = {k: v for k, v in os.environ.items() if not k.startswith("TEN_BAGGER_")}
    return {
        **base,
        "HOME": str(tmp_path / "home"),
        "TEN_BAGGER_ENV_FILE": "/nonexistent",
        "TEN_BAGGER_PYTHON": str(fake),
        "TEN_BAGGER_ORCA_BIN": "/nonexistent",
        "TEN_BAGGER_YF_CACHE_DIR": str(tmp_path / "yf"),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


def make_repo(tmp_path: Path, prefix: str, clone_before_app: bool = False) -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(remote), str(seed))
    work = tmp_path / "work"
    if clone_before_app:
        (seed / "README.md").write_text("monorepo root\n")
        git(seed, "add", "-A")
        git(
            seed,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-q",
            "-m",
            "root",
        )
        git(seed, "push", "-q", "origin", "main")
        git(tmp_path, "clone", "-q", str(remote), str(work))
    app = seed / prefix
    (app / "scripts").mkdir(parents=True)
    (app / "scripts" / "README").write_text("stub\n")
    ledger = app / "content" / "ledger"
    ledger.mkdir(parents=True)
    for m in ("KR", "US"):
        (ledger / f"{m}.json").write_text('{"asOfDate": "2026-11-01"}\n')
    git(seed, "add", "-A")
    git(
        seed,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "-m",
        "seed",
    )
    git(seed, "push", "-q", "origin", "main")
    if not clone_before_app:
        git(tmp_path, "clone", "-q", str(remote), str(work))
    return remote, work


@pytest.mark.parametrize("prefix", ["", "apps/tenbagger/"])
def test_daily_and_ledger_land_under_the_app_folder(tmp_path: Path, env: dict, prefix: str) -> None:
    remote, work = make_repo(tmp_path, prefix)
    env["TEN_BAGGER_REPO"] = str(work)

    subprocess.run([str(SCRIPT), "2026-12-03"], env=env, check=True, capture_output=True, text=True)

    tree = git(work, "ls-tree", "-r", "--name-only", "origin/main")
    assert f"{prefix}content/daily/2026-12-03.json" in tree.splitlines()
    assert '"2026-12-03"' in git(work, "show", f"origin/main:{prefix}content/ledger/KR.json")
    assert git(work, "log", "-3", "--format=%s", "origin/main").splitlines()[:2] == [
        "chore: ledger regenerate asOfDate=2026-12-03",
        "chore: daily report 2026-12-03",
    ]


@pytest.mark.parametrize("prefix", ["", "apps/tenbagger/"])
def test_rerun_skips_a_published_day(tmp_path: Path, env: dict, prefix: str) -> None:
    remote, work = make_repo(tmp_path, prefix)
    env["TEN_BAGGER_REPO"] = str(work)
    subprocess.run([str(SCRIPT), "2026-12-03"], env=env, check=True, capture_output=True)

    rerun = subprocess.run(
        [str(SCRIPT), "2026-12-03"], env=env, check=True, capture_output=True, text=True
    )

    assert "skip daily" in rerun.stderr
    assert "skip ledger" in rerun.stderr


def test_monorepo_clone_made_before_the_app_landed(tmp_path: Path, env: dict) -> None:
    remote, work = make_repo(tmp_path, "apps/tenbagger/", clone_before_app=True)
    env["TEN_BAGGER_REPO"] = str(work)

    subprocess.run([str(SCRIPT), "2026-12-03"], env=env, check=True, capture_output=True)

    tree = git(work, "ls-tree", "-r", "--name-only", "origin/main").splitlines()
    assert "apps/tenbagger/content/daily/2026-12-03.json" in tree
    assert "content/daily/2026-12-03.json" not in tree


def test_monorepo_leftovers_outside_the_app_do_not_block_the_push(
    tmp_path: Path, env: dict
) -> None:
    remote, work = make_repo(tmp_path, "apps/tenbagger/")
    env["TEN_BAGGER_REPO"] = str(work)
    (work / "apps" / "tenbagger" / "content" / "ledger" / "KR.json").write_text("dirty\n")
    (work / "stray.txt").write_text("untracked outside the app\n")
    git(work, "add", "stray.txt")

    subprocess.run([str(SCRIPT), "2026-12-03"], env=env, check=True, capture_output=True)

    tree = git(work, "ls-tree", "-r", "--name-only", "origin/main").splitlines()
    assert "apps/tenbagger/content/daily/2026-12-03.json" in tree
    assert "stray.txt" not in tree


def _seed_edge_baseline(work: Path, env: dict, tmp_path: Path) -> None:
    edge = work / "content" / "edge-baseline"
    edge.mkdir(parents=True)
    (edge / "2026-11-20.json").write_text('{"old": true}\n')
    git(work, "add", "-A")
    git(work, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "old")
    git(work, "push", "-q", "origin", "main")
    (tmp_path / "pit" / "fundamentals").mkdir(parents=True)
    env["PIT_DATA_DIR"] = str(tmp_path / "pit")


def test_friday_ledger_replaces_the_edge_baseline(tmp_path: Path, env: dict) -> None:
    remote, work = make_repo(tmp_path, "")
    env["TEN_BAGGER_REPO"] = str(work)
    _seed_edge_baseline(work, env, tmp_path)

    subprocess.run([str(SCRIPT), "2026-12-04"], env=env, check=True, capture_output=True)

    tree = git(work, "ls-tree", "-r", "--name-only", "origin/main").splitlines()
    assert "content/edge-baseline/2026-12-04.json" in tree
    assert "content/edge-baseline/2026-11-20.json" not in tree


def test_failed_edge_baseline_keeps_the_old_one_and_the_ledger(tmp_path: Path, env: dict) -> None:
    remote, work = make_repo(tmp_path, "")
    env["TEN_BAGGER_REPO"] = str(work)
    _seed_edge_baseline(work, env, tmp_path)
    env["EDGE_FAIL"] = "1"

    run = subprocess.run(
        [str(SCRIPT), "2026-12-04"], env=env, check=True, capture_output=True, text=True
    )

    assert "keeping the previous baseline" in run.stderr
    old = git(work, "show", "origin/main:content/edge-baseline/2026-11-20.json")
    assert old == '{"old": true}\n'
    assert '"2026-12-04"' in git(work, "show", "origin/main:content/ledger/KR.json")
