"""The dependency declaration matches the environment the tests run in.

``pip check`` cannot do this for the project's own pins: the editable install's metadata is only refreshed
by a rebuild, so it can be older than ``pyproject.toml``. These tests read the two declaration files and the
installed distributions' metadata directly. Nothing is installed, imported from the packages, or downloaded.
"""

from __future__ import annotations

import importlib.metadata as metadata
import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "requirements-lock.txt"
PYPROJECT = ROOT / "pyproject.toml"
PROJECT_NAME = "applied-ai-capstone-starter"
# What ``pip freeze --exclude-editable`` leaves out: the project itself and the installer.
NOT_FROZEN = {PROJECT_NAME, "pip", "setuptools", "wheel", "distribute"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _lock_lines() -> list[str]:
    return [line for line in LOCK.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]


def _lock_requirements() -> list[Requirement]:
    return [Requirement(line) for line in _lock_lines()]


def _pinned_version(req: Requirement) -> str:
    specs = list(req.specifier)
    assert len(specs) == 1 and specs[0].operator == "==" and "*" not in specs[0].version, str(req)
    return specs[0].version


def _lock_versions(*, this_platform_only: bool) -> dict[str, str]:
    return {
        _norm(req.name): _pinned_version(req)
        for req in _lock_requirements()
        if not this_platform_only or req.marker is None or req.marker.evaluate()
    }


def _installed() -> dict[str, metadata.Distribution]:
    found: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if name:
            found.setdefault(_norm(name), dist)
    return found


def _declared() -> dict[str, list[Requirement]]:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    groups = {"dependencies": project["dependencies"], **project.get("optional-dependencies", {})}
    return {group: [Requirement(text) for text in items] for group, items in groups.items()}


def test_every_lock_line_is_one_exact_pin_without_hashes_or_options():
    lines = _lock_lines()
    assert len(lines) == 107
    for line in lines:
        assert not line.startswith("-") and "--hash" not in line and " @ " not in line, line
        req = Requirement(line)
        assert not req.extras and req.url is None, line
        _pinned_version(req)


def test_lock_names_are_unique():
    names = [_norm(req.name) for req in _lock_requirements()]
    assert sorted(names) == sorted(set(names))


def test_only_pywin32_carries_a_marker_and_it_is_windows_only():
    marked = {_norm(req.name): str(req.marker) for req in _lock_requirements() if req.marker is not None}
    assert marked == {"pywin32": 'sys_platform == "win32"'}


def test_mcp_itself_requires_pywin32_only_on_windows():
    wants = [Requirement(text) for text in metadata.distribution("mcp").requires or []]
    pywin32 = [req for req in wants if _norm(req.name) == "pywin32"]
    assert pywin32, "mcp no longer declares pywin32; the lock marker needs a review"
    for req in pywin32:
        assert req.marker is not None
        assert not req.marker.evaluate({"sys_platform": "linux", "extra": ""})
        assert not req.marker.evaluate({"sys_platform": "darwin", "extra": ""})
    assert any(req.marker.evaluate({"sys_platform": "win32", "extra": ""}) for req in pywin32)


def test_lock_equals_the_installed_environment():
    locked = _lock_versions(this_platform_only=True)
    installed = {name: dist.version for name, dist in _installed().items() if name not in NOT_FROZEN}
    assert set(installed) - set(locked) == set(), "installed but not in requirements-lock.txt"
    assert set(locked) - set(installed) == set(), "in requirements-lock.txt but not installed"
    assert {n: (locked[n], installed[n]) for n in locked if locked[n] != installed[n]} == {}


def test_every_pyproject_pin_is_exact_locked_and_installed():
    locked = _lock_versions(this_platform_only=False)
    installed = _installed()
    declared = _declared()
    assert {_norm(r.name) for r in declared["dependencies"]} >= {"mcp", "fastapi", "uvicorn", "langgraph", "litellm"}
    for group, reqs in declared.items():
        for req in reqs:
            name, version = _norm(req.name), _pinned_version(req)
            assert req.marker is None and not req.extras, f"{group}: {req}"
            assert locked.get(name) == version, f"{group}: {req} is not the locked version ({locked.get(name)})"
            assert name in installed and installed[name].version == version, f"{group}: {req} is not installed"


def test_installed_packages_satisfy_each_others_requirements():
    """What ``pip check`` reports, plus the project's own pins from pyproject.toml. Unrequested extras are ignored."""
    installed = _installed()
    wanted: list[tuple[str, Requirement]] = [
        (PROJECT_NAME + " (pyproject.toml)", req) for reqs in _declared().values() for req in reqs
    ]
    for name, dist in installed.items():
        if name != PROJECT_NAME:
            wanted += [(name, Requirement(text)) for text in dist.requires or []]
    problems = []
    for owner, req in wanted:
        if req.marker is not None and not req.marker.evaluate({"extra": ""}):
            continue
        target = installed.get(_norm(req.name))
        if target is None:
            problems.append(f"{owner} needs {req}: not installed")
        elif not req.specifier.contains(target.version, prereleases=True):
            problems.append(f"{owner} needs {req}: found {target.version}")
    assert problems == []


@pytest.mark.parametrize(
    ("owner", "extra", "name"),
    [("litellm", "mcp", "mcp"), ("litellm", "proxy", "mcp")],
)
def test_known_unrequested_extra_mismatch_is_still_the_documented_one(owner, extra, name):
    """Known limitation (docs/m6_p1_closure_report.md, section 5): LiteLLM's optional MCP bridge wants mcp 2.x.

    The project does not request these extras. If this stops failing to match, the limitation text is out of date.
    """
    version = metadata.version(name)
    reqs = [
        req
        for req in (Requirement(text) for text in metadata.distribution(owner).requires or [])
        if _norm(req.name) == name and req.marker is not None and req.marker.evaluate({"extra": extra})
        and not req.marker.evaluate({"extra": ""})
    ]
    assert reqs, f"{owner}[{extra}] no longer requires {name}"
    assert all(not req.specifier.contains(version, prereleases=True) for req in reqs)
