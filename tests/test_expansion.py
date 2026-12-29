import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import app
import management as m


class ExpansionTests(unittest.TestCase):
    def test_rates(self):
        _, old = m.process_rates({"pid": 1, "read_bytes": 10, "write_bytes": 20}, None, 10)
        rates, _ = m.process_rates({"pid": 1, "read_bytes": 30, "write_bytes": 30}, old, 12)
        self.assertEqual(rates["disk_read_bps"], 10)
        self.assertEqual(rates["disk_write_bps"], 5)

    def test_backup_schedule_never_reuses_name(self):
        with tempfile.TemporaryDirectory() as folder:
            rule = m.save_rule(folder, "test", "backup", 15, folder)
            self.assertEqual(m.claim_due_rules(folder, rule["next"])[0]["action"], "backup")
            self.assertEqual(m.claim_due_rules(folder, rule["next"]), [])
            with self.assertRaises(ValueError):
                m.save_rule(folder, "test", "backup", 15, None)

    def test_alerts_and_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            m.save_alerts(folder, True, 80, 90)
            self.assertEqual(len(m.resource_alerts(folder, {"cpu_percent": 85,
                "memory_total_bytes": 100, "memory_used_bytes": 95})), 2)
            m.save_usb_profile(folder, "test", "05ac", "1234", True)
            self.assertTrue(m.usb_profiles(folder, "test")["05ac:1234"])

    def test_display_rejects_running(self):
        with patch.object(app, "get_vm", return_value={"state": "running"}):
            with self.assertRaises(app.ManagerError):
                app.display_layout("test", ["1920x1080"])

    def test_multi_folder(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "CONFIG_DIR", Path(folder)), \
             patch.object(app, "get_vm", return_value={"state": "stopped", "details": {}}), \
             patch.object(app, "load_shared_folders", return_value={}):
            mpath = Path(folder) / "shared"
            mpath.mkdir()
            app.set_extra_share("test", "projects", str(mpath))
            self.assertEqual(app.share_root("test", "projects"), mpath.resolve())
            app.set_extra_share("test", "projects")
            with self.assertRaises(app.ManagerError):
                app.share_root("test", "projects")

    def test_host_sample(self):
        sample, state = m.host_sample()
        self.assertIn("cpu_percent", sample)
        if state:
            sample, _ = m.host_sample(state)
            self.assertTrue(sample["cpu_percent"] is None or 0 <= sample["cpu_percent"] <= 100)


if __name__ == "__main__":
    unittest.main()
