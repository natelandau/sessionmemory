"""Tests that machine readable output stays unstyled in a shell that forces color.

These run the CLI in a real subprocess rather than through `CliRunner`. Rich decides
whether it may emit color when the console is built, which happens at import, so an
in-process test that sets `FORCE_COLOR` afterwards is deciding nothing: it would pass
before the fix as well as after it. The environment has to be set before the process
starts, the way a shell sets it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sessionmemory.lib import agentguide
from sessionmemory.lib.bootstrap import initialize

ESCAPE = b"\x1b["

# argv[0] would be the console script in real use, but running the entry point through
# the interpreter needs no assumption about where the script was installed.
CLI = [sys.executable, "-c", "from sessionmemory.entry import main; main()"]

# What the repository owner's shell exports. FORCE_COLOR alone is not enough: rich also
# needs a terminal type it can name a color system for.
COLORED = {"FORCE_COLOR": "3", "CLICOLOR": "1", "COLORTERM": "truecolor", "TERM": "xterm-256color"}


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[bytes]:
    """Invoke the CLI in a subprocess and return its raw bytes.

    Args:
        env (dict[str, str]): The environment to start the process with.
        *args: Arguments passed to the CLI.

    Returns:
        subprocess.CompletedProcess[bytes]: The finished process, output undecoded.
    """
    return subprocess.run([*CLI, *args], capture_output=True, env=env, check=False)


@pytest.fixture
def colored(tmp_path):
    """Build a vault and a registered project, and force color the way a shell does.

    The registration output is asserted to carry escapes, which is what proves the
    environment really is forcing color. Without that, every assertion below could pass
    for the trivial reason that nothing was ever styled.
    """
    vault = tmp_path / "vault"
    initialize(vault)
    project = tmp_path / "a-project-with-a-deliberately-long-directory-name"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True)

    env = {
        **os.environ,
        **COLORED,
        "SESSIONMEMORY_VAULT": str(vault),
        "SESSIONMEMORY_EMBEDDER": "stub",
    }
    registered = _run(env, "project", "register", "--cwd", str(project))
    assert registered.returncode == 0
    assert ESCAPE in registered.stdout

    return env, project


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["project", "--json"], id="project"),
        pytest.param(
            ["new", "learning", "--title", "t", "--summary", "s", "--json"], id="new-learning"
        ),
        pytest.param(
            ["new", "backlog", "--kind", "feat", "--size", "S", "--title", "t", "--json"],
            id="new-backlog",
        ),
        pytest.param(["search", "anything", "--json"], id="search"),
        pytest.param(["search", "anything", "--specs", "--json"], id="search-specs"),
        pytest.param(["session-context", "--json"], id="session-context"),
        pytest.param(["reindex", "--json"], id="reindex"),
        pytest.param(["write-log", "--session-id", "s", "--title", "t", "--json"], id="write-log"),
    ],
)
def test_json_output_is_parseable_in_a_colored_shell(colored, arguments):
    """Emit JSON a caller can parse even where the environment demands color.

    `--json` exists so an agent can read the id and path of the note it just wrote rather
    than scrape the prose line, so one escape sequence in the payload defeats the flag.
    """
    env, project = colored
    result = _run(env, *arguments, "--cwd", str(project))

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict | list)


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["learning", "--title", "prose learning", "--summary", "s"], id="learning"),
        pytest.param(["spec", "--title", "prose spec"], id="spec"),
        pytest.param(["plan", "--title", "prose plan"], id="plan"),
        pytest.param(["runbook", "--title", "prose runbook"], id="runbook"),
        pytest.param(["reference", "--title", "prose reference"], id="reference"),
        pytest.param(
            ["backlog", "--kind", "feat", "--size", "S", "--title", "prose backlog"], id="backlog"
        ),
    ],
)
def test_new_prose_output_is_unstyled_in_a_colored_shell(colored, arguments):
    """Verify every `new` subcommand prints its values without escape codes."""
    env, project = colored
    result = _run(env, "new", *arguments, "--cwd", str(project))

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    lines = result.stdout.decode().splitlines()
    assert lines
    assert Path(lines[-1]).is_file()


def test_write_log_prose_output_is_unstyled_in_a_colored_shell(colored):
    """Verify write-log prints the bare path of the page it wrote where color is forced."""
    env, project = colored
    result = _run(
        env, "write-log", "--session-id", "s", "--title", "prose log", "--cwd", str(project)
    )

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    lines = result.stdout.decode().splitlines()
    assert len(lines) == 1
    assert Path(lines[0]).is_file()


@pytest.mark.parametrize(
    ("kind", "tail"),
    [("project", ""), ("learnings", "/learnings"), ("backlog", "/backlog.md")],
)
def test_path_output_is_unstyled_in_a_colored_shell(colored, kind, tail):
    """Verify path prints a bare, unwrapped path where color is forced."""
    env, project = colored
    slug = project.name
    expected = f"{env['SESSIONMEMORY_VAULT']}/projects/{slug}{tail}\n"

    result = _run(env, "path", kind, "--cwd", str(project))

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    assert result.stdout.decode() == expected


def test_version_is_unstyled_in_a_colored_shell(colored):
    """Emit `--version` bare, since the plugin's hooks parse it to pick a CLI."""
    env, _project = colored
    result = _run(env, "--version")

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    assert result.stdout.strip().count(b".") == 2


def test_doctor_json_output_is_parseable_in_a_colored_shell(colored):
    """Emit `doctor --json` unstyled, even though it takes no `--cwd` to route through.

    `doctor` reports across the whole vault rather than one project, so it has no
    `--cwd` option to share with the other commands in the parametrized case above.
    """
    env, _project = colored
    result = _run(env, "doctor", "--json")

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict | list)


def test_register_json_output_is_parseable_in_a_colored_shell(tmp_path):
    """Emit `project register --json` parseable, even where color is forced.

    `register_command` takes `as_json` straight from its option, and this write path has
    no other `--json` coverage.
    A fresh, unregistered directory is used rather than the `colored` fixture's project,
    since that one is already registered and a second registration would refuse instead
    of writing.
    """
    vault = tmp_path / "vault"
    initialize(vault)
    project = tmp_path / "a-project-not-yet-registered"
    project.mkdir()
    env = {**os.environ, **COLORED, "SESSIONMEMORY_VAULT": str(vault)}

    result = _run(env, "project", "register", "--cwd", str(project), "--json")

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    payload = json.loads(result.stdout)
    assert payload["registered"] is True


def test_prose_for_a_person_keeps_its_styling(colored):
    """Leave human output styled, so the fix is scoped to what a caller parses."""
    env, project = colored
    result = _run(env, "project", "register", "--cwd", str(project))

    assert result.returncode != 0
    assert ESCAPE in result.stdout + result.stderr


def test_session_context_and_search_prose_stay_unstyled_and_unwrapped(colored):
    """Emit `session-context` and `search` prose unstyled, with a long path kept on one line.

    Both go through `emit_value`, which a caller redirects or parses whole rather than
    reads on a screen, so an escape sequence or a soft-wrapped path defeats them the
    same way it would defeat `--json`. The `colored` fixture's project directory has a
    deliberately long name, which pushes the page path past a terminal's default width.
    """
    env, project = colored
    created = _run(
        env,
        "new",
        "learning",
        "--title",
        "wok maintenance",
        "--summary",
        "s",
        "--cwd",
        str(project),
        "--json",
    )
    assert created.returncode == 0
    page_path = json.loads(created.stdout)["path"]

    context_result = _run(env, "session-context", "--cwd", str(project))
    assert context_result.returncode == 0
    assert ESCAPE not in context_result.stdout

    # The stub embeds a query identical to the page's text at distance 0, a hit under any
    # cutoff. `--` keeps the page's leading `---` from reading as an option.
    page_text = Path(page_path).read_text(encoding="utf-8")
    search_result = _run(env, "search", "--cwd", str(project), "--", page_text)
    assert search_result.returncode == 0
    assert ESCAPE not in search_result.stdout
    text = search_result.stdout.decode()
    assert page_path in text
    # A path this long is one Rich would soft-wrap unless emit_value disables that;
    # finding it whole on its own line proves the newline is not embedded mid-path.
    assert any(line.strip() == page_path for line in text.splitlines())


@pytest.fixture
def colored_checkout(tmp_path):
    """Build a vault, a registered git checkout, and a vault CLAUDE.local.md, with color forced."""
    vault = tmp_path / "vault"
    initialize(vault)
    repo = tmp_path / "a-checkout-with-a-deliberately-long-directory-name"
    repo.mkdir()
    for args in (["init", "-q", "."], ["commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    env = {
        **os.environ,
        **COLORED,
        "SESSIONMEMORY_VAULT": str(vault),
        "SESSIONMEMORY_EMBEDDER": "stub",
    }
    assert _run(env, "project", "register", "--cwd", str(repo)).returncode == 0
    (vault / "projects" / repo.name / "local").mkdir(parents=True, exist_ok=True)
    (vault / "projects" / repo.name / "local" / "CLAUDE.local.md").write_text("notes\n")
    skill = vault / "projects" / repo.name / "local" / "claude" / "skills" / "deploy-check"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# deploy-check\n")
    return env, repo


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["local", "status", "--json"], id="local-status"),
        pytest.param(["local", "sync", "--json"], id="local-sync"),
    ],
)
def test_local_json_output_is_parseable_in_a_colored_shell(colored_checkout, arguments):
    """Emit `local` JSON unstyled, since the SessionStart hook parses `local sync --json`."""
    env, repo = colored_checkout
    result = _run(env, *arguments, "--cwd", str(repo))

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    names = [item["name"] for item in json.loads(result.stdout)["entries"]]
    assert names == ["CLAUDE.local.md", "skills/deploy-check"]


@pytest.mark.parametrize("as_json", [True, False], ids=["json", "path"])
def test_local_adopt_output_is_parseable_in_a_colored_shell(colored_checkout, as_json):
    """Verify `local adopt` prints its JSON or vault paths unstyled in a colored shell."""
    env, repo = colored_checkout
    rule = repo / ".claude" / "rules" / "r.md"
    rule.parent.mkdir(parents=True)
    rule.write_text("# rule\n")
    flags = ["--json"] if as_json else []

    result = _run(env, "local", "adopt", "rules/r.md", *flags, "--cwd", str(repo))

    assert result.returncode == 0, result.stderr
    assert ESCAPE not in result.stdout
    if as_json:
        adopted = json.loads(result.stdout)["adopted"]
        assert [item["name"] for item in adopted] == ["rules/r.md"]
        target = Path(adopted[0]["target"])
    else:
        target = Path(result.stdout.decode().strip())
    assert target.name == "r.md"
    assert target.is_file()
    assert rule.is_symlink()


@pytest.mark.parametrize("as_json", [True, False], ids=["json", "names"])
def test_local_decline_output_is_parseable_in_a_colored_shell(colored_checkout, as_json):
    """Verify `local decline` prints its JSON or recorded names unstyled in a colored shell."""
    env, repo = colored_checkout
    flags = ["--json"] if as_json else []

    result = _run(env, "local", "decline", "rules/r.md", *flags, "--cwd", str(repo))

    assert result.returncode == 0, result.stderr
    assert ESCAPE not in result.stdout
    if as_json:
        assert json.loads(result.stdout) == {"declined": ["rules/r.md"]}
    else:
        assert result.stdout.decode().strip() == "rules/r.md"


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        pytest.param("--skill", agentguide.skill(), id="skill"),
        pytest.param("--prompt", agentguide.PROMPT, id="prompt"),
    ],
)
def test_agent_text_prints_bare_with_no_vault_configured(tmp_path, flag, expected):
    """Print the agent guide and prompt unstyled, and before any vault is set up.

    A person pastes the prompt into an agent, and the agent reads the guide whole, so an
    escape sequence corrupts both. Neither needs a vault, since the guide is what an agent
    reads to find out there is none.
    """
    env = {key: value for key, value in os.environ.items() if key != "SESSIONMEMORY_VAULT"}
    env |= {**COLORED, "HOME": str(tmp_path)}

    result = _run(env, flag)

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    assert result.stdout.decode() == f"{expected}\n"


def test_project_remove_json_output_is_parseable_in_a_colored_shell(colored, tmp_path):
    """Emit `project remove --json` parseable, even where color is forced."""
    env, project = colored
    slug = json.loads(_run(env, "project", "--cwd", str(project), "--json").stdout)["slug"]

    result = subprocess.run(
        [*CLI, "project", "remove", slug, "--yes", "--json"],
        capture_output=True,
        env=env,
        cwd=tmp_path,
        check=False,
    )

    assert result.returncode == 0
    assert ESCAPE not in result.stdout
    assert json.loads(result.stdout)["slug"] == slug
