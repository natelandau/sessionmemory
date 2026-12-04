"""Tests for translating machine-specific paths in shared local entries."""

from __future__ import annotations

from pathlib import Path

import pytest

from sessionmemory.lib import machinepaths
from sessionmemory.lib.machinepaths import CHECKOUT_PLACEHOLDER as CHECKOUT
from sessionmemory.lib.machinepaths import HOME_PLACEHOLDER as HOME
from sessionmemory.lib.machinepaths import ForeignHome

ALEX_HOME = Path("/Users/alex")
ALEX_CHECKOUT = Path("/Users/alex/repos/api")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('"Read(//Users/alex/.claude/**)"', f'"Read(/{HOME}/.claude/**)"'),
        ('"Bash(/Users/alex/repos/api/run.sh)"', f'"Bash({CHECKOUT}/run.sh)"'),
        ('"/Users/alex/repos/api"', f'"{CHECKOUT}"'),
        ('"/Users/alex/repos/api-tools/x"', f'"{HOME}/repos/api-tools/x"'),
        ('"/Users/alexis/x"', '"/Users/alexis/x"'),
        ('"/data/Users/alex/x"', '"/data/Users/alex/x"'),
        ("{broken /Users/alex/x", f"{{broken {HOME}/x"),
        ('"/Users/alex+old/x"', '"/Users/alex+old/x"'),
        ('"/Users/alex/repos/api@2/x"', f'"{HOME}/repos/api@2/x"'),
        ('"Bash(cd /Users/alex/repos/api&&make)"', f'"Bash(cd {CHECKOUT}&&make)"'),
        ('"Bash(ls /Users/alex/repos/api|wc)"', f'"Bash(ls {CHECKOUT}|wc)"'),
    ],
)
def test_to_vault_replaces_whole_paths(text, expected):
    """Verify the checkout and home folder become placeholders only as whole paths."""
    assert machinepaths.to_vault(text, home=ALEX_HOME, checkout=ALEX_CHECKOUT) == expected


SAM_HOME = Path("/home/sam")
SAM_CHECKOUT = Path("/home/sam/code/api")


@pytest.mark.parametrize(
    ("home", "checkout", "text", "elsewhere"),
    [
        (
            ALEX_HOME,
            ALEX_CHECKOUT,
            '["Read(//Users/alex/.x/**)", "Bash(/Users/alex/repos/api/a.sh)"]',
            '["Read(//home/sam/.x/**)", "Bash(/home/sam/code/api/a.sh)"]',
        ),
        (
            ALEX_HOME,
            Path("/opt/work/api"),
            '["Bash(/opt/work/api/a.sh)", "Read(//Users/alex/x)"]',
            '["Bash(/home/sam/code/api/a.sh)", "Read(//home/sam/x)"]',
        ),
        (ALEX_HOME, ALEX_HOME, '["Read(//Users/alex/.x)"]', '["Read(//home/sam/.x)"]'),
        (
            ALEX_HOME,
            Path("/Users/alex/My Repos/api"),
            '["Bash(/Users/alex/My Repos/api/a.sh)"]',
            '["Bash(/home/sam/code/api/a.sh)"]',
        ),
        (
            Path("/Users/jos\u00e9"),
            Path("/Users/jos\u00e9/repos/api"),
            '["Bash(/Users/jos\u00e9/repos/api/a.sh)", "Read(//Users/jos\u00e9/x)"]',
            '["Bash(/home/sam/code/api/a.sh)", "Read(//home/sam/x)"]',
        ),
    ],
)
def test_vault_copy_round_trips_and_moves_between_machines(home, checkout, text, elsewhere):
    """Verify a stored copy restores on its own machine and names the other machine's paths there."""
    stored = machinepaths.to_vault(text, home=home, checkout=checkout)

    assert machinepaths.to_checkout(stored, home=home, checkout=checkout) == text
    assert machinepaths.to_checkout(stored, home=SAM_HOME, checkout=SAM_CHECKOUT) == elsewhere


@pytest.mark.parametrize(
    ("home", "text", "expected"),
    [
        (ALEX_HOME, "see /Users/alex/notes", None),
        (ALEX_HOME, "see /Users/Shared/notes", None),
        (ALEX_HOME, "deploy to /home/ubuntu/app", None),
        (ALEX_HOME, "one\nrun /Users/sam/bin/x", ForeignHome(line=2, path="/Users/sam")),
        (ALEX_HOME, "/srv/Users/sam/x", None),
        (Path("/home/kim"), "Read(//home/sam/.x)", ForeignHome(line=1, path="/home/sam")),
        (Path("/home/kim"), "/home/linuxbrew/.linuxbrew/bin/x", None),
        (Path("/home/kim"), "/Users/sam/x", None),
        (Path("/var/home/kim"), "/Users/sam/x and /home/sam", None),
        (Path("/home/kim@corp.example"), "see /home/kim@corp.example/notes", None),
        (ALEX_HOME, "My home is /Users/alex.", None),
        (ALEX_HOME, "ask /Users/sam.", ForeignHome(line=1, path="/Users/sam")),
        (ALEX_HOME, "see /Users/alex.old/x", ForeignHome(line=1, path="/Users/alex.old")),
    ],
)
def test_first_foreign_home(home, text, expected):
    """Verify only another home under this machine's top folder, outside shared ones, is found."""
    assert machinepaths.first_foreign_home(text, home=home) == expected
