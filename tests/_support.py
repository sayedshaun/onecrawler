from __future__ import annotations

import importlib.util
import sys
import tomllib
import types
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _project_version() -> str:
    """The version in pyproject.toml, else the installed one, else 0.0.0."""
    pyproject = ROOT / "pyproject.toml"
    if pyproject.is_file():
        project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
        if "version" in project:
            return project["version"]
    try:
        return version("onecrawler")
    except PackageNotFoundError:
        return "0.0.0"


def ensure_package(name: str) -> types.ModuleType:
    module = sys.modules.get(name)
    package_path = ROOT.joinpath(*name.split("."))

    if module is None:
        module = types.ModuleType(name)
        module.__path__ = [str(package_path)] if package_path.is_dir() else []
        sys.modules[name] = module

    elif hasattr(module, "__path__") and package_path.is_dir():
        path = str(package_path)
        if path not in module.__path__:
            module.__path__.append(path)

    if name == "onecrawler" and not hasattr(module, "__version__"):
        module.__version__ = _project_version()

    parts = name.split(".")

    for i in range(1, len(parts)):
        parent_name = ".".join(parts[:i])
        child_name = parts[i]

        parent = sys.modules.get(parent_name)
        child = sys.modules.get(".".join(parts[: i + 1]))

        if parent and child:
            setattr(parent, child_name, child)

    return module


def load_module(name: str, relative_path: str):
    module = sys.modules.get(name)
    if module is not None:
        return module

    path = ROOT / relative_path
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {name} from {path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    ensure_package(name)
    return module


def load_settings_modules():
    """The browser, llm and crawler settings modules."""
    from onecrawler.settings import browser, crawler, llm

    return browser, llm, crawler


def load_link_modules():
    from onecrawler.crawler.link import deep, helper

    return helper, deep


def install_curl_cffi_stub() -> None:
    if "curl_cffi.requests" in sys.modules:
        return

    curl_cffi = types.ModuleType("curl_cffi")
    requests = types.ModuleType("curl_cffi.requests")

    class AsyncSession:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

        async def close(self):
            return None

    requests.AsyncSession = AsyncSession
    curl_cffi.requests = requests
    sys.modules["curl_cffi"] = curl_cffi
    sys.modules["curl_cffi.requests"] = requests


def install_trafilatura_stub() -> None:
    if "trafilatura" in sys.modules:
        return

    trafilatura = types.ModuleType("trafilatura")

    def fetch_url(*args, **kwargs):
        return None

    def extract(*args, **kwargs):
        return None

    trafilatura.fetch_url = fetch_url
    trafilatura.extract = extract
    sys.modules["trafilatura"] = trafilatura
