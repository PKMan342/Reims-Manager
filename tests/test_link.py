import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import app


class LinkTests(unittest.TestCase):
    def test_resumable_upload_and_location(self):
        with tempfile.TemporaryDirectory() as d, patch.object(app, "get_vm", return_value={"state": "running"}), \
                patch.object(app, "share_root", return_value=Path(d)) as root:
            def call(action, **kw):
                return app.guest_link_dispatch("test", {"action": action, "location": "projects", **kw})
            start = call("file.begin_upload", path="example.txt")
            handle = {k: start[k] for k in ("upload_id", "temp_path")}
            chunk = base64.b64encode(b"hello").decode()
            call("file.upload_chunk", **handle, data=chunk, offset=0)
            call("file.upload_chunk", **handle, data=chunk, offset=0)
            self.assertEqual(call("file.upload_status", **handle)["size"], 5)
            call("file.finish_upload", **handle, path="example.txt")
            self.assertEqual((Path(d) / "example.txt").read_bytes(), b"hello")
            root.assert_called_with("test", "projects")

    def test_upload_refuses_different_retry(self):
        with tempfile.TemporaryDirectory() as d, patch.object(app, "get_vm", return_value={"state": "running"}), \
                patch.object(app, "share_root", return_value=Path(d)):
            start = app.guest_link_dispatch("test", {"action": "file.begin_upload", "path": "x"})
            handle = {k: start[k] for k in ("upload_id", "temp_path")}
            for data in (b"abc", b"xyz"):
                request = {"action": "file.upload_chunk", **handle, "offset": 0,
                           "data": base64.b64encode(data).decode()}
                if data == b"xyz":
                    with self.assertRaises(app.ManagerError):
                        app.guest_link_dispatch("test", request)
                else:
                    app.guest_link_dispatch("test", request)

    def test_stopped_guest_rejected(self):
        with patch.object(app, "get_vm", return_value={"state": "stopped"}):
            with self.assertRaises(app.ManagerError):
                app.guest_link_dispatch("test", {"action": "status"})


if __name__ == "__main__":
    unittest.main()
