"""The write credential: loaded only in writer.py, only for a real write,
never by a browser prompt (ticket 05)."""

import ast
import pathlib

import pytest

from pmtriage import policy
from pmtriage.writer import Writer, WriterError, authenticated_client

from .conftest import ROOT
from .test_writer_filing import AUTOMATIC, PROPOSAL, _setup

SRC = pathlib.Path(ROOT) / "src" / "pmtriage"


def test_a_missing_credentials_file_is_an_error(tmp_path):
    with pytest.raises(WriterError, match="cannot read"):
        authenticated_client(str(tmp_path / "nowhere"))


@pytest.mark.parametrize(
    "text",
    ["not an ini file", "[1]\nconsumer_key = pmtriage\n", "[other]\nx = 1\n"],
    ids=["garbage", "incomplete", "wrong-section"],
)
def test_an_invalid_credentials_file_is_an_error(tmp_path, text):
    path = tmp_path / "credentials"
    path.write_text(text)
    with pytest.raises(WriterError, match="invalid Launchpad credentials"):
        authenticated_client(str(path))


def test_a_real_write_without_credentials_stops_before_any_intent(tmp_path):
    _, store, filing, _ = _setup(tmp_path, lp=None)
    state = tmp_path / "state"
    pol = tmp_path / "policy.toml"
    pol.write_text(AUTOMATIC)
    writer = Writer(
        "unattended",
        policy.load(str(pol)),
        state_dir=str(state),
        team_mapping=None,
        store=store,
        credentials=str(tmp_path / "nowhere"),
    )
    with pytest.raises(WriterError):
        writer.file_bug("leftover-binary", PROPOSAL, filing, current_age=5.0)
    assert store.intents() == []


WRITE_LOGIN = {"login_with", "Credentials", "credentials", "authenticated_client"}


def _write_login_uses(path):
    """Names in ``path`` that load or use the write login."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            if node.module and node.module.startswith("launchpadlib.credentials"):
                found.add(node.module)
            found |= {a.name for a in node.names} & WRITE_LOGIN
        elif isinstance(node, ast.Import):
            found |= {a.name for a in node.names if a.name.startswith("launchpadlib.credentials")}
        elif isinstance(node, ast.Attribute) and node.attr in {
            "login_with",
            "authenticated_client",
        }:
            found.add(node.attr)
        elif isinstance(node, ast.Name) and node.id in {"login_with", "Credentials"}:
            found.add(node.id)
    return found


def test_nothing_outside_the_writer_loads_the_write_login():
    users = {
        str(p.relative_to(SRC)): uses
        for p in SRC.rglob("*.py")
        if p.name != "writer.py" and (uses := _write_login_uses(p))
    }
    assert users == {}
    assert _write_login_uses(SRC / "writer.py")  # the check sees the writer's own use


@pytest.mark.parametrize(
    "code",
    [
        "from launchpadlib.credentials import Credentials\n",
        "import launchpadlib.credentials\n",
        "from launchpadlib.launchpad import Launchpad\nLaunchpad.login_with('x', 'production')\n",
        "from pmtriage.writer import authenticated_client\n",
        "from . import writer\nwriter.authenticated_client('p')\n",
    ],
)
def test_the_import_check_catches_a_planted_write_login(tmp_path, code):
    path = tmp_path / "planted.py"
    path.write_text(code)
    assert _write_login_uses(path)


VALID = (
    "[1]\nconsumer_key = pmtriage\nconsumer_secret = \n"
    "access_token = token\naccess_secret = secret\n"
)


def test_a_client_that_cannot_connect_is_an_error_not_a_traceback(tmp_path, monkeypatch):
    import launchpadlib.launchpad

    def refused(*args, **kwargs):
        raise OSError("connection refused")  # stands for any failure of the service root read

    monkeypatch.setattr(launchpadlib.launchpad.Launchpad, "__init__", refused)
    path = tmp_path / "credentials"
    path.write_text(VALID)
    with pytest.raises(WriterError, match="cannot connect to Launchpad"):
        authenticated_client(str(path))
