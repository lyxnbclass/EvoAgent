from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from evoagent.cli import main


class CommandLineTests(unittest.TestCase):
    def test_demo_list_and_show_use_persisted_experiment(self) -> None:
        with TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "demo.sqlite3"
            self.assertEqual(main(["demo", "--db", str(database)]), 0)
            self.assertEqual(main(["list", "--db", str(database)]), 0)

            # The demo prints its experiment ID before the status summary.
            # Querying through show confirms the same SQLite-backed record is readable.
            from evoagent.storage.sqlite_store import SQLiteStore

            with SQLiteStore(database) as store:
                experiments = store.list_experiments()
                self.assertEqual(len(experiments), 1)
                experiment_id = experiments[0].experiment_id
            self.assertEqual(
                main(["show", "--db", str(database), "--experiment-id", experiment_id]),
                0,
            )


if __name__ == "__main__":
    unittest.main()
