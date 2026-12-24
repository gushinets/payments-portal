import ast
import inspect
import tomllib
from importlib.metadata import metadata, version

from conftest import PROJECT


def test_f01_isolated_distribution_and_three_operations(sdk):
    project = tomllib.loads((PROJECT / "pyproject.toml").read_text())["project"]
    assert project["name"] == "payments-portal-sdk"
    assert project["requires-python"] == ">=3.12,<3.13"
    assert project["dependencies"] == ["httpx>=0.28.1,<0.29"]
    assert version(project["name"]) == project["version"]
    installed = metadata(project["name"])
    assert installed["Requires-Python"].replace(" ", "") == project["requires-python"]
    lock = tomllib.loads((PROJECT / "uv.lock").read_text())
    assert [row["version"] for row in lock["package"] if row["name"] == "httpx"] == ["0.28.1"]
    assert all("path" not in row["source"] and "directory" not in row["source"] for row in lock["package"])
    assert all("editable" not in row["source"] for row in lock["package"] if row["name"] != project["name"])
    assert {
        name for name, _ in inspect.getmembers(sdk.PortalClient, inspect.isfunction) if not name.startswith("_")
    } == {
        "begin",
        "exchange",
        "introspect",
        "aclose",
    }
    for path in (PROJECT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            modules = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert all(module.split(".")[0] not in {"app", "scope_guard", "fitcheck"} for module in modules)
