"""The code, the manifests and the README's Dependencies section must agree. No network.

Copy this file into the server's tests/ folder and fill in the three dicts below.
"""
import ast
import functools
import importlib.metadata
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Import name to package name, for a package that may not be installed where this test runs.
# An installed one is looked up, so readability finds readability-lxml by itself.
PACKAGE = {"yaml": "pyyaml"}
# Import name to the reason it is in no manifest: optional, or on no package index, such as a
# sibling checkout. The README must name each one.
NOT_ON_AN_INDEX = {}
# Package name to the reason it is declared but never imported, such as a plugin.
NOT_IMPORTED = {}
# Folders that hold no code of the server, for a copy with no .git.
NOT_THE_SERVER = {"venv", "env", "node_modules", "build", "dist", "site-packages"}


def key(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def own_names(files):
    """Names the server answers for. A module inside a package counts only through its package,
    so pkg/adapters/mcp.py never hides an import of the real mcp. The checkout's own folder name
    proves nothing: a server in a folder named chess may import the real chess."""
    paths = set(files) | {parent for path in files for parent in path.parents if parent.name}
    return {path.stem for path in paths if not (ROOT / path.parent / "__init__.py").exists()}


def python_files():
    """The tracked Python files. A copy with no .git, such as a shipped tree, is walked instead."""
    try:
        listed = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    except OSError:
        listed = []
    if listed:
        return [Path(name) for name in listed if (ROOT / name).exists()]
    paths = [path.relative_to(ROOT) for path in sorted(ROOT.rglob("*.py"))]
    return [path for path in paths if not any(part in NOT_THE_SERVER or part.startswith(".") for part in path.parts[:-1])]


@functools.cache
def installed():
    """Import name to the packages that provide it here. It reads every installed package, so once."""
    return importlib.metadata.packages_distributions()


def packages(top):
    """The packages that may provide this import name. Declaring one of them is enough."""
    return {key(PACKAGE[top])} if top in PACKAGE else {key(name) for name in installed().get(top, [top])}


def outside_imports():
    """Import name to the file that imports it, for the server's own code. Tests are left out."""
    files = python_files()
    own = own_names(files)
    found = {}
    for path in files:
        if "tests" in path.parts or path.name.startswith(("test_", "conftest")):
            continue
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module]
            else:
                continue
            for top in (name.split(".")[0] for name in names):
                if top not in own and top not in sys.stdlib_module_names:
                    found.setdefault(top, str(path))
    return found


def manifests():
    """Each manifest's requirements as {package name: the whole line}."""
    lines = {}
    if (ROOT / "requirements.txt").exists():
        lines["requirements.txt"] = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    if (ROOT / "pyproject.toml").exists():
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        block = re.search(r"^dependencies\s*=\s*\[(.*?)\]\s*(?:#.*)?$", text, re.M | re.S)
        if block:
            inner = re.sub(r"^\s*#.*$", "", block.group(1), flags=re.M)
            lines["pyproject.toml"] = [a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', inner)]
    assert lines, "no requirements.txt and no dependencies in pyproject.toml"
    out = {}
    for manifest, items in lines.items():
        items = [item.split(" #")[0].strip() for item in items]
        out[manifest] = {key(re.match(r"[\w.-]+", item).group()): item for item in items if re.match(r"\w", item)}
    return out


def test_every_import_is_declared_in_every_manifest():
    wanted = {name: path for name, path in outside_imports().items() if name not in NOT_ON_AN_INDEX}
    assert wanted, "the scan found no outside import, so it checked nothing"
    for manifest, declared in manifests().items():
        assert {name: path for name, path in wanted.items() if not packages(name) & set(declared)} == {}, f"imported but not in {manifest}"


def test_every_declared_package_has_a_version_limit():
    for manifest, declared in manifests().items():
        assert [item for item in declared.values() if not re.search(r"[<>=~]=?\s*\d", item)] == [], manifest


def test_nothing_is_declared_that_is_not_used():
    used = {key(name) for name in NOT_IMPORTED}.union(*map(packages, outside_imports()))
    for manifest, declared in manifests().items():
        assert set(declared) - used == set(), f"in {manifest} but never imported"


def test_every_exception_is_still_true():
    found, declared = outside_imports(), set().union(*manifests().values())
    assert [name for name in NOT_ON_AN_INDEX if name not in found] == [], "nothing imports it any more"
    assert [name for name in NOT_ON_AN_INDEX if packages(name) & declared] == [], "it is declared now"
    assert [name for name in NOT_IMPORTED if key(name) not in declared] == [], "it is not declared any more"
    assert {key(name) for name in NOT_IMPORTED} & set().union(*map(packages, found)) == set(), "it is imported now"


def test_the_mcp_pin_keeps_its_exact_bounds():
    line = next(item for item in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                if re.match(r"mcp\b", item))
    assert re.findall(r"(>=|<=|<|>|==|~=)\s*([\d.]+)", line.split("#")[0]) == [(">=", "1.26"), ("<", "3")], line


def test_the_readme_lists_every_dependency():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "\n## Dependencies\n" in readme, "README.md has no Dependencies section"
    section = readme.split("\n## Dependencies\n", 1)[1].split("\n## ", 1)[0]
    named = {key(name) for name in re.findall(r"`([\w.-]+)", section)}
    wanted = set().union(*manifests().values()) | {key(name) for name in NOT_ON_AN_INDEX}
    assert wanted - named == set()
