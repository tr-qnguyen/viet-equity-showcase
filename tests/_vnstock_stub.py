"""Import project modules that depend on vnstock WITHOUT importing the real vnstock.

Why this exists
    `import vnstock` (4.0.5, with vnai 2.5.6) has side effects at import time: it asks PyPI for
    an update notice and starts a background thread that writes AGENTS.md into the current
    working directory and instruction files into the user's home folder. Tests must not do that.

How it works
    import_without_vnstock("data_ingestion") puts small stand-in modules for
    vnstock / vnstock.api / vnstock.api.financial into sys.modules ONLY while that one import
    runs, blocks network sockets during the import, and then removes the stand-ins again.

    So the stub is not left behind for other tests: a later `import vnstock` anywhere in the
    same process still gets the real package. The only lasting effect is that the imported
    project module (data_ingestion) keeps a reference to the stand-in `Finance` class. Every
    test replaces `data_ingestion.Finance` with its own fake anyway, and the stand-in refuses
    to be used, so a test that forgets to patch it fails loudly instead of calling the API.

    If the module was already imported earlier in the same process, it is returned as it is.

This file does not start with "test", so unittest discovery does not collect it.
"""
import importlib
import socket
import sys
import types
from unittest import mock

STUB_MODULE_NAMES = (
    "vnstock",
    "vnstock.api",
    "vnstock.api.financial",
    "vnstock.explorer",
    "vnstock.explorer.vci",
    "vnstock.explorer.vci.financial",
)


class StubFinance:
    """Stand-in for vnstock.api.financial.Finance. Tests must replace it with a fake."""

    is_vnstock_test_stub = True

    def __init__(self, *args, **kwargs):
        raise RuntimeError(
            "The vnstock stub Finance was called. Patch data_ingestion.Finance with a test fake."
        )


def _refuse_network(*args, **kwargs):
    raise RuntimeError("Network access is blocked while importing project modules in tests.")


def _build_stub_modules() -> dict:
    stubs = {name: types.ModuleType(name) for name in STUB_MODULE_NAMES}
    for module in stubs.values():
        module.is_vnstock_test_stub = True
    stubs["vnstock"].api = stubs["vnstock.api"]
    stubs["vnstock.api"].financial = stubs["vnstock.api.financial"]
    stubs["vnstock.api.financial"].Finance = StubFinance
    stubs["vnstock"].explorer = stubs["vnstock.explorer"]
    stubs["vnstock.explorer"].vci = stubs["vnstock.explorer.vci"]
    stubs["vnstock.explorer.vci"].financial = stubs["vnstock.explorer.vci.financial"]
    stubs["vnstock.explorer.vci.financial"].Finance = StubFinance
    return stubs


def import_without_vnstock(module_name: str):
    """Import `module_name` with vnstock replaced by a stub and the network blocked."""
    if module_name in sys.modules:
        module = sys.modules[module_name]
        finance = getattr(module, "Finance", None)
        if finance is not None and not getattr(finance, "is_vnstock_test_stub", False):
            raise RuntimeError(
                f"{module_name} was already imported with the REAL vnstock in this process; "
                "import it through import_without_vnstock() first."
            )
        return module

    previous = {name: sys.modules.get(name) for name in STUB_MODULE_NAMES}
    sys.modules.update(_build_stub_modules())
    try:
        with mock.patch.object(socket.socket, "connect", side_effect=_refuse_network), \
                mock.patch.object(socket, "create_connection", side_effect=_refuse_network):
            return importlib.import_module(module_name)
    finally:
        # Remove the stand-ins so they cannot leak into unrelated tests.
        for name, original in previous.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
