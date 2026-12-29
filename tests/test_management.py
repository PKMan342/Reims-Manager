import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import app
import management as m


class ManagementTests(unittest.TestCase):
    def test_requirements(self):
        with patch.object(m.platform, "system", return_value="Linux"), patch.object(m.platform, "machine", return_value="x86_64"):
            self.assertTrue(m.requirements({"cpus": 2, "total_memory_gb": 8})["supported"])
            self.assertFalse(m.requirements({"cpus": 1, "total_memory_gb": 4})["supported"])

    def test_snapshots(self):
        rows = m.parse_snapshots("name   taken                space\nBefore update  2026-12-29 12:34:56  2 GB")
        self.assertEqual(rows[0]["name"], "Before update")
        for value in ("", "--bad", "a\nb"):
            with self.assertRaises(ValueError):
                m.snapshot_name(value)

    def test_profiles(self):
        with tempfile.TemporaryDirectory() as d:
            m.save_profile(d, "Daily", {"cpus": 4, "name": "private", "storage_dir": "/private"})
            self.assertEqual(m.profiles(d)["Daily"], {"cpus": 4})
            with self.assertRaises(ValueError):
                m.save_profile(d, "Daily", {})
            m.delete_profile(d, "Daily")
            self.assertEqual(m.profiles(d), {})

    def test_backup_roundtrip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "vm"
            source.mkdir()
            (source / "vm.toml").write_text('name = "vm"')
            (source / "disk.qcow2").write_bytes(b"disk contents")
            archive = root / "backup.zip"
            m.backup_vm(source, archive)
            self.assertIn("disk.qcow2", m.verify_backup(archive))
            with self.assertRaises(ValueError):
                m.backup_vm(source, archive)
            m.restore_backup(archive, root / "restored")
            self.assertEqual((root / "restored/disk.qcow2").read_bytes(), b"disk contents")
            with self.assertRaises(FileExistsError):
                m.restore_backup(archive, root / "restored")

    def test_reject_bad_backup(self):
        with tempfile.TemporaryDirectory() as d:
            archive = Path(d) / "bad.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("../escape", "bad")
                z.writestr(".reims-backup-manifest.json", json.dumps({"version": 1, "files": {"../escape": "x"}}))
            with self.assertRaises(ValueError):
                m.verify_backup(archive)

    def test_schedule_claim_once(self):
        with tempfile.TemporaryDirectory() as d:
            rule = m.save_rule(d, "test", "start", 15)
            due = m.claim_due_rules(d, rule["next"] + 1)
            self.assertEqual(len(due), 1)
            self.assertEqual(m.claim_due_rules(d, rule["next"] + 2), [])
            m.remove_rule(d, rule["id"])
            self.assertEqual(m.automation_rules(d), [])

    def test_process_sample(self):
        import os
        sample, state = m.process_sample(os.getpid())
        if __import__("platform").system() == "Linux":
            self.assertTrue(sample["available"])
            second, _ = m.process_sample(os.getpid(), state)
            self.assertIsNotNone(second["cpu_percent"])

    def test_backup_rejects_symlink(self):
        import os
        if os.name == "nt":
            self.skipTest("Symlink creation may require Windows privileges")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            vm = root / "vm"
            vm.mkdir()
            (vm / "vm.toml").write_text('name = "vm"')
            (vm / "link").symlink_to(root)
            with self.assertRaises(ValueError):
                m.backup_vm(vm, root / "backup.zip")

    @patch.object(app, "get_vm", return_value={"state": "running"})
    def test_running_snapshot_rejected(self, _):
        with self.assertRaises(app.ManagerError):
            app.snapshot_action("test", "take", "before")

    @patch.object(app, "get_vm", return_value={"state": "stopped"})
    @patch.object(app, "supported_settings", return_value={"forward"})
    @patch.object(app, "run_reims", return_value="ok")
    @patch.object(app, "log_operation")
    def test_forward_local_only(self, _, run, settings, vm):
        app.set_port_forwards("test", [["tcp", "2222", "22"]])
        run.assert_called_once_with("set", "test", "--forward", "tcp:127.0.0.1:2222-:22")
        with self.assertRaises(app.ManagerError):
            app.set_port_forwards("test", [["tcp", "0", "22"]])


if __name__ == "__main__":
    unittest.main()
