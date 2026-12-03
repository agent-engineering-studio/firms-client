from __future__ import annotations

import ast
from pathlib import Path

import firms_client

SRC = Path(firms_client.__file__).parent

#: Limen and its other libraries. Limen pins all of them: if one imported
#: another, Limen would get a circular dependency and pins in conflict.
#: ``limen_common`` is the exception: the shared building blocks, which import
#: no Limen library themselves.
ALLOWED = {"limen_common"}
FORBIDDEN = {
    "limen",
    "dpc_radar",
    "ispra_idrogeo",
    "rainfall_thresholds",
    "egms_client",
    "effis_client",
    "fwi_chain",
    "glofas_ewds",
    "copernicus_ems",
    "ingv_shakemap",
    "imageserver_export",
    "mcp_geo_server",
    "limen_core",
}


def test_version_is_exposed() -> None:
    assert firms_client.__version__


def test_the_package_imports_no_sister_library() -> None:
    found = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            found += [f"{path.name}: {n}" for n in names if _limen(n.split(".")[0])]
    assert found == []


def _limen(top: str) -> bool:
    """A Limen library other than ``limen_common``: listed, or any ``limen_*`` package."""
    return top not in ALLOWED and (top in FORBIDDEN or top.startswith("limen_"))


def test_limen_common_is_allowed_and_the_others_are_not() -> None:
    assert not _limen("limen_common") and not _limen("httpx")
    assert _limen("limen") and _limen("limen_core") and _limen("limen_something_new")
    assert _limen("effis_client") and _limen("glofas_ewds")


#: Calls that read the clock: ``date.today()``, ``datetime.now()`` and the like.
CLOCK = {("date", "today"), ("datetime", "now"), ("datetime", "utcnow"), ("datetime", "today")}
CLOCK |= {("time", name) for name in ("time", "time_ns", "monotonic", "localtime", "gmtime")}


def test_nothing_in_the_library_reads_the_clock() -> None:
    """A function that needs today takes it; only the command line reads the clock."""
    found = []
    for path in SRC.rglob("*.py"):
        if path.name == "cli.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and (node.func.value.id, node.func.attr) in CLOCK
            ):
                found.append(f"{path.name}:{node.lineno}: {node.func.value.id}.{node.func.attr}()")
    assert found == []


def test_llms_txt_names_every_public_name() -> None:
    llms = (Path(__file__).parents[1] / "docs" / "llms.txt").read_text(encoding="utf-8")
    assert [name for name in firms_client.__all__ if name not in llms] == []
