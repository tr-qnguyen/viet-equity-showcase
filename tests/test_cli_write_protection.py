"""Pass 5.1: every command that WRITES a database needs an explicit --db and refuses the production database
unless --allow-production-write is given. The same cases run against the three write CLIs:

    company_evidence.py   (loads an evidence pack into the evidence tables)
    company_profile.py    (fetches VCI profiles over the network, then writes company_profile)
    profile_extraction.py (writes extracted / LLM evidence rows)

config.DB_PATH is pointed at a temporary stand-in, so the real production database is never involved. The
work each command would do is replaced by a mock, so a refused command is shown to stop BEFORE any write,
network request or model client.
"""
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import company_evidence as ce   # noqa: E402
import company_profile as cp    # noqa: E402
import config                   # noqa: E402
import database                 # noqa: E402
import profile_extraction as pe  # noqa: E402


def _run_evidence(argv):
    with mock.patch.object(ce, "load_evidence_pack", return_value={"rejected": []}) as work:
        return _call(ce.main, ["pack.json", *argv]), work


def _run_profile(argv):
    with mock.patch.object(cp, "ingest_company_profiles", return_value={"saved": [], "failed": {}}) as work, \
            mock.patch.object(cp, "fetch_profile_sources") as fetch:
        code = _call(cp.main, ["AAA", *argv])
    assert not fetch.called      # the network fetcher is only reached through the mocked ingest
    return code, work


def _run_extraction(argv):
    with mock.patch.object(pe, "run_profile_extraction", return_value=[]) as work, \
            mock.patch.object(pe, "OllamaClient") as client:
        code = _call(pe.main, ["AAA", "--llm", "never", *argv])
    if not work.called:
        assert not client.called  # refused before a model client is created
    return code, work


def _call(main, argv):
    with mock.patch("requests.post") as post, mock.patch("requests.get") as get, \
            mock.patch("builtins.print"), mock.patch("sys.stderr", new_callable=io.StringIO):
        try:
            code = main(argv)
        except SystemExit as stop:
            code = stop.code
    assert (post.call_count, get.call_count) == (0, 0)
    return code


COMMANDS = {"company_evidence": _run_evidence, "company_profile": _run_profile,
            "profile_extraction": _run_extraction}


class TestWriteCommandsProtectProduction(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        (self.folder / "data").mkdir()
        self.production = self.folder / "data" / "financial_data.db"
        sqlite3.connect(self.production).close()
        self.scratch = self.folder / "scratch.db"
        sqlite3.connect(self.scratch).close()
        self.production_bytes = self.production.read_bytes()
        patch = mock.patch.object(config, "DB_PATH", self.production)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)

    def tearDown(self):
        self.assertEqual(self.production.read_bytes(), self.production_bytes)   # never touched

    def assertRefused(self, *argv):
        for name, run in COMMANDS.items():
            with self.subTest(command=name, argv=argv):
                code, work = run(list(argv))
                self.assertEqual(code, 2)
                self.assertFalse(work.called)

    def assertAllowed(self, *argv, expected_db):
        for name, run in COMMANDS.items():
            with self.subTest(command=name, argv=argv):
                code, work = run(list(argv))
                self.assertEqual(code, 0)
                self.assertTrue(work.called)
                db_argument = 0 if name == "profile_extraction" else 1     # (db, ...) vs (pack|tickers, db)
                self.assertEqual(Path(work.call_args.args[db_argument]).resolve(),
                                 expected_db.resolve())

    def test_missing_db_argument_is_refused(self):
        self.assertRefused()

    def test_scratch_database_runs(self):
        self.assertAllowed("--db", str(self.scratch), expected_db=self.scratch)

    def test_production_absolute_path_is_refused(self):
        self.assertRefused("--db", str(self.production))

    def test_production_relative_paths_are_refused(self):
        previous = os.getcwd()
        os.chdir(self.folder)
        try:
            self.assertRefused("--db", os.path.join("data", "financial_data.db"))
            self.assertRefused("--db", os.path.join(".", "data", "..", "data", "financial_data.db"))
        finally:
            os.chdir(previous)

    def test_production_with_explicit_opt_in_runs(self):
        self.assertAllowed("--db", str(self.production), "--allow-production-write", expected_db=self.production)

    def test_hard_link_to_production_is_refused(self):
        link = self.folder / "innocent_name.db"
        try:
            os.link(self.production, link)
        except OSError as error:
            self.skipTest(f"hard links not available: {error}")
        self.assertTrue(database.is_production_database(link, self.production))
        self.assertRefused("--db", str(link))

    def test_symlink_to_production_is_refused(self):
        link = self.folder / "link.db"
        try:
            link.symlink_to(self.production)
        except OSError as error:
            self.skipTest(f"symbolic links need a privilege this account does not have: {error}")
        self.assertRefused("--db", str(link))

    @unittest.skipUnless(sys.platform == "win32", "directory junctions are a Windows feature")
    def test_directory_junction_to_production_folder_is_refused(self):
        # A junction is the link type an ordinary Windows account can create; it redirects a folder.
        import _winapi
        junction = self.folder / "j"
        _winapi.CreateJunction(str(self.folder / "data"), str(junction))
        target = junction / "financial_data.db"
        self.assertTrue(target.is_file())
        self.assertTrue(database.is_production_database(target, self.production))
        self.assertRefused("--db", str(target))

    def test_nonexistent_db_file_is_refused_and_not_created(self):
        missing = self.folder / "typo.db"
        self.assertRefused("--db", str(missing))
        self.assertFalse(missing.exists())

    def test_a_different_database_with_the_same_file_name_is_not_production(self):
        (self.folder / "copy").mkdir()
        copy = self.folder / "copy" / "financial_data.db"
        copy.write_bytes(self.production_bytes)               # byte-identical copy, different file
        self.assertFalse(database.is_production_database(copy, self.production))
        self.assertAllowed("--db", str(copy), expected_db=copy)

    def test_help_still_works_and_documents_the_flag(self):
        for name, module in (("company_evidence", ce), ("company_profile", cp), ("profile_extraction", pe)):
            with self.subTest(command=name):
                out = io.StringIO()
                with redirect_stdout(out), self.assertRaises(SystemExit) as stop:
                    module.main(["--help"])
                self.assertEqual(stop.exception.code, 0)
                self.assertIn("--allow-production-write", out.getvalue())
                self.assertIn("--db", out.getvalue())


class TestPythonApisAreNotBlocked(unittest.TestCase):
    """The guard is a command-line guard: programmatic callers (and the existing tests) keep working."""

    def test_api_functions_keep_their_signatures(self):
        import inspect
        self.assertEqual(list(inspect.signature(ce.load_evidence_pack).parameters)[:2], ["pack_path", "db_path"])
        self.assertEqual(list(inspect.signature(cp.ingest_company_profiles).parameters)[:2], ["symbols", "db_path"])
        self.assertTrue(callable(pe.is_production_database))

    def test_ingest_company_profiles_writes_a_scratch_database_directly(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "scratch.db"
            sqlite3.connect(db).close()
            fetcher = mock.Mock(return_value={"details": {}, "errors": {"AAA": "offline"}})
            result = cp.ingest_company_profiles(["AAA"], db, fetcher=fetcher)
            self.assertEqual(result, {"saved": [], "failed": {"AAA": "offline"}})


if __name__ == "__main__":
    unittest.main()
