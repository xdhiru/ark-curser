import os
import unittest
from pathlib import Path

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from tasks.handle_trading_posts import WorkerConfig

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "Templates"


class TestWorkerConfig(unittest.TestCase):
    def test_every_worker_template_exists(self):
        for name, (category, template_name) in WorkerConfig.WORKERS.items():
            with self.subTest(worker=name):
                self.assertTrue(
                    (TEMPLATES / f"{template_name}.png").exists(),
                    f"Missing template for {name}: {template_name}.png",
                )
                self.assertTrue(
                    (TEMPLATES / f"operator-categories-{category}-icon.png").exists(),
                    f"Missing category icon for {name}: {category}",
                )

    def test_all_char_name_templates_are_registered(self):
        disk_templates = {
            p.stem for p in TEMPLATES.glob("char-name-*.png")
        }
        registered_templates = set(WorkerConfig.TEMPLATE_NAMES)
        self.assertEqual(sorted(disk_templates - registered_templates), [])
        self.assertEqual(sorted(registered_templates - disk_templates), [])

    def test_lookup_tables_are_consistent(self):
        self.assertEqual(len(WorkerConfig.WORKERS), len(WorkerConfig.TEMPLATE_NAMES))
        for name, (_, template_name) in WorkerConfig.WORKERS.items():
            self.assertEqual(WorkerConfig.TEMPLATE_TO_NAME[template_name], name)

    def test_curse_workers_are_known(self):
        for name in WorkerConfig.CURSE_WORKERS:
            self.assertIn(name, WorkerConfig.WORKERS)


if __name__ == "__main__":
    unittest.main()
