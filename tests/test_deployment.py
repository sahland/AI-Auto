import tempfile
import unittest

from pathlib import Path

from adapters.codex.deployment import (
    COMPONENTS,
    RECEIPT,
    deploy,
    rollback,
)


class DeploymentTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        (self.root / ".git").mkdir()

        self.instructions = self.root / "AGENTS.md"
        self.instructions.write_text("Existing instructions\n")

        self.relative = next(iter(COMPONENTS))

    def test_dry_run(self):
        result = deploy(self.root)

        self.assertEqual(result["status"], "DRY_RUN")
        self.assertFalse((self.root / RECEIPT).exists())

        for relative in COMPONENTS:
            self.assertFalse((self.root / relative).exists())

    def test_install(self):
        result = deploy(self.root, apply=True)

        self.assertEqual(result["status"], "INSTALLED")
        self.assertTrue((self.root / RECEIPT).is_file())

        for relative, source in COMPONENTS.items():
            self.assertEqual(
                (self.root / relative).read_bytes(),
                source.read_bytes(),
            )

    def test_idempotent_install(self):
        deploy(self.root, apply=True)

        result = deploy(self.root, apply=True)

        self.assertEqual(
            result["status"], "ALREADY_INSTALLED"
        )

    def test_preserve_existing_instructions(self):
        deploy(self.root, apply=True)
        rollback(self.root, apply=True)

        self.assertEqual(
            self.instructions.read_text(),
            "Existing instructions\n",
        )

    def test_conflict_rejected(self):
        target = self.root / self.relative
        target.parent.mkdir(parents=True)
        target.write_text("Existing component")

        with self.assertRaises(ValueError):
            deploy(self.root, apply=True)

        self.assertEqual(
            target.read_text(), "Existing component"
        )

        self.assertFalse((self.root / RECEIPT).exists())

        for relative in COMPONENTS:
            if relative != self.relative:
                self.assertFalse(
                    (self.root / relative).exists()
                )

    def test_rollback(self):
        deploy(self.root, apply=True)

        preview = rollback(self.root)
        self.assertEqual(preview["status"], "DRY_RUN")
        self.assertTrue((self.root / RECEIPT).exists())

        result = rollback(self.root, apply=True)

        self.assertEqual(result["status"], "ROLLED_BACK")

        for relative in COMPONENTS:
            self.assertFalse((self.root / relative).exists())

        self.assertFalse((self.root / RECEIPT).exists())

    def test_modified_component_blocks_rollback(self):
        deploy(self.root, apply=True)

        target = self.root / self.relative
        target.write_text("User modification")

        with self.assertRaises(ValueError):
            rollback(self.root, apply=True)

        self.assertEqual(
            target.read_text(), "User modification"
        )

        for relative in COMPONENTS:
            self.assertTrue((self.root / relative).exists())

    def test_symlink_rejected(self):
        external = self.root / "external"
        external.mkdir()

        (self.root / ".codex").symlink_to(
            external, target_is_directory=True
        )

        with self.assertRaises(ValueError):
            deploy(self.root, apply=True)

        self.assertEqual(list(external.iterdir()), [])

    def test_invalid_receipt_rejected(self):
        deploy(self.root, apply=True)

        (self.root / RECEIPT).write_text(
            '{"schema_version": 1, "files": {}}'
        )

        with self.assertRaises(ValueError):
            rollback(self.root, apply=True)

        for relative in COMPONENTS:
            self.assertTrue((self.root / relative).exists())

    def test_rollback_without_installation(self):
        result = rollback(self.root, apply=True)

        self.assertEqual(
            result["status"], "NOT_INSTALLED"
        )


if __name__ == "__main__":
    unittest.main()
