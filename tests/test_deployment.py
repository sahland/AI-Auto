import tempfile
import unittest

from pathlib import Path

from core.platform_support import WINDOWS
from adapters.codex.deployment import (
    COMPONENTS,
    RECEIPT,
    deploy,
    rollback,
)


@unittest.skipIf(WINDOWS, "Auxiliary Codex deployment bundle is unsupported on native Windows")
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


class WorkSkillInstallationTests(unittest.TestCase):
    def setUp(self):
        import subprocess
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.skill = self.root / ".agents/skills/aiauto-work"

    def install(self, **kwargs):
        from adapters.codex.deployment import install_work
        return install_work(self.root, **kwargs)

    def test_fresh_install_and_identical_update(self):
        self.assertEqual(self.install()["status"], "INSTALLED")
        before = (self.skill / "SKILL.md").stat().st_ino
        self.assertEqual(self.install()["status"], "ALREADY_INSTALLED")
        self.assertEqual((self.skill / "SKILL.md").stat().st_ino, before)

    def test_customized_install_requires_explicit_replacement(self):
        self.install()
        pointer = self.skill / "controller-root"
        original = pointer.read_bytes()
        pointer.write_text("custom")
        unrelated = self.skill / "notes"
        unrelated.write_text("keep")
        skill = self.skill / "SKILL.md"
        skill.write_text("custom instructions")
        with self.assertRaisesRegex(ValueError, "--replace"):
            self.install()
        self.assertEqual(skill.read_text(), "custom instructions")
        self.assertEqual(pointer.read_text(), "custom")
        self.assertEqual(self.install(replace=True)["status"], "REPLACED")
        self.assertEqual(pointer.read_bytes(), original)
        self.assertEqual(unrelated.read_text(), "keep")

    def test_symlink_component_and_file_are_rejected_even_with_replace(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / ".agents").symlink_to(outside, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            self.install(replace=True)
        self.assertEqual(list(outside.iterdir()), [])
        (self.root / ".agents").unlink()
        self.install()
        victim = outside / "keep"
        victim.write_text("keep")
        skill = self.skill / "SKILL.md"
        skill.write_text("custom instructions")
        pointer = self.skill / "controller-root"
        pointer.unlink()
        pointer.symlink_to(victim)
        with self.assertRaises((OSError, ValueError)):
            self.install(replace=True)
        self.assertEqual(victim.read_text(), "keep")
        self.assertEqual(skill.read_text(), "custom instructions")

    def test_requires_explicit_git_root(self):
        from adapters.codex.deployment import install_work
        child = self.root / "child"
        child.mkdir()
        with self.assertRaises(ValueError):
            install_work(child)

    def test_interruption_after_publication_leaves_recoverable_partial_install(self):
        import subprocess
        import sys

        script = """
import os
import sys
from adapters.codex import deployment

def terminate_after(publish):
    def interrupted(*args, **kwargs):
        publish(*args, **kwargs)
        os._exit(73)
    return interrupted

if hasattr(deployment, "publish_new"):
    deployment.publish_new = terminate_after(deployment.publish_new)
else:
    os.link = terminate_after(os.link)
deployment.install_work(sys.argv[1])
"""
        stopped = subprocess.run([sys.executable, "-c", script, str(self.root)])
        self.assertEqual(stopped.returncode, 73)
        installed = self.skill / "SKILL.md"
        self.assertEqual(installed.stat().st_nlink, 1)
        self.assertFalse((self.skill / "controller-root").exists())
        self.install()
        self.assertEqual(self.install()["status"], "ALREADY_INSTALLED")

    def test_unrelated_hard_link_is_rejected_even_with_replace(self):
        import os

        self.install()
        installed = self.skill / "SKILL.md"
        alias = self.skill / (".11111111111111111111111111111111.tmp")
        os.link(installed, alias)
        for replace in (False, True):
            with self.assertRaises(ValueError):
                self.install(replace=replace)
        self.assertTrue(installed.samefile(alias))

    def test_exclusive_publication_preserves_a_racing_destination(self):
        from unittest.mock import patch
        from adapters.codex import deployment

        publish = deployment.publish_new

        def create_destination_first(fd, source, destination):
            (self.skill / destination).write_text("concurrent edit")
            publish(fd, source, destination)

        with patch.object(deployment, "publish_new", side_effect=create_destination_first):
            with self.assertRaises(FileExistsError):
                self.install()
        self.assertEqual((self.skill / "SKILL.md").read_text(), "concurrent edit")
