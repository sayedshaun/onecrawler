from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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

    if name == "onecrawler":
        if not hasattr(module, "__version__"):
            version_str = None
            try:
                import re

                pyproject_path = ROOT / "pyproject.toml"
                with pyproject_path.open("r", encoding="utf-8") as f:
                    content = f.read()
                match = re.search(r'(?m)^version\s*=\s*["\']([^"\']+)["\']', content)
                if match:
                    version_str = match.group(1)
            except Exception:
                pass

            if not version_str:
                try:
                    from importlib.metadata import version

                    version_str = version("onecrawler")
                except Exception:
                    pass

            module.__version__ = version_str or "0.0.0"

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
    import onecrawler.settings.browser as browser
    import onecrawler.settings.crawler as crawler
    import onecrawler.settings.llm as llm

    return browser, llm, crawler


def load_link_modules():
    import onecrawler.crawler.link.deep as deep
    import onecrawler.crawler.link.helper as helper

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
