"""Checks that tests/_vnstock_stub.py keeps the real vnstock out of the tests.

No network, no database. Run from the project folder:
    python -m unittest tests.test_vnstock_stub_isolation -v
"""
import socket
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for folder in (PROJECT_ROOT, TESTS_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from _vnstock_stub import STUB_MODULE_NAMES, StubFinance, import_without_vnstock  # noqa: E402

data_ingestion = import_without_vnstock("data_ingestion")


class TestStubIsolation(unittest.TestCase):
    def test_data_ingestion_is_bound_to_the_stub_not_the_real_finance(self):
        self.assertIs(data_ingestion.Finance, StubFinance)

    def test_the_stub_finance_refuses_to_be_used(self):
        # A test that forgets to patch Finance must fail, never call the real API.
        with self.assertRaises(RuntimeError):
            data_ingestion.Finance(symbol="AAA", source="VCI")

    def test_stub_modules_do_not_stay_in_sys_modules(self):
        # After the import, the stand-ins are removed, so unrelated tests are not affected.
        for name in STUB_MODULE_NAMES:
            module = sys.modules.get(name)
            self.assertFalse(getattr(module, "is_vnstock_test_stub", False),
                             f"stub module {name} leaked into sys.modules")

    def test_real_vnstock_was_not_imported_by_the_test_setup(self):
        # Importing the real package would have run its PyPI check and AGENTS.md writer.
        self.assertNotIn("vnstock.api.financial", sys.modules)

    def test_network_is_blocked_during_a_stubbed_import(self):
        name = "_vnstock_stub_network_probe"
        original_create_connection = socket.create_connection
        sys.modules.pop(name, None)

        # A throwaway module whose import tries to open a socket.
        source = (
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('127.0.0.1', 9), timeout=0.1)\n"
            "    BLOCKED = False\n"
            "except RuntimeError:\n"
            "    BLOCKED = True\n"
        )
        loader_dir = Path(self._temp_dir())
        (loader_dir / f"{name}.py").write_text(source, encoding="utf-8")
        sys.path.insert(0, str(loader_dir))
        try:
            module = import_without_vnstock(name)
        finally:
            sys.path.remove(str(loader_dir))
            sys.modules.pop(name, None)
        self.assertTrue(module.BLOCKED)
        self.assertIs(socket.create_connection, original_create_connection)   # restored afterwards

    def _temp_dir(self) -> str:
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return temp.name


if __name__ == "__main__":
    unittest.main()
