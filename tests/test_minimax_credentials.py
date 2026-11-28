import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from desktop import minimax_credentials as credentials


class TestMiniMaxCredentials(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.store = credentials.MiniMaxCredentials(self.directory)
        self.key = "synthetic-minimax-credential-created-for-unit-tests"

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows DPAPI")
    def test_real_dpapi_roundtrip_replace_and_clear(self):
        self.assertIsNone(self.store.get())
        self.store.save("global", self.key)
        paths = list(self.directory.iterdir())
        self.assertEqual(paths, [self.store.path])
        encrypted = paths[0].read_bytes()
        self.assertNotIn(self.key.encode(), encrypted)
        self.assertNotIn(b"global", encrypted)
        fresh = credentials.MiniMaxCredentials(self.directory)
        self.assertEqual(fresh.get(), ("global", self.key))
        fresh.save("cn", self.key+"-2")
        self.assertNotEqual(self.store.path.read_bytes(), encrypted)
        self.assertEqual(self.store.get(), ("cn", self.key+"-2"))
        self.store.clear()
        fresh.clear()
        self.assertIsNone(fresh.get())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_refuses_save_when_dpapi_unavailable(self):
        with patch.object(credentials.sys, "platform", "linux"):
            with self.assertRaisesRegex(OSError, "Windows") as call:
                self.store.save("cn", self.key)
        self.assertNotIn(self.key, str(call.exception))
        self.assertEqual(list(self.directory.iterdir()), [])

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows DPAPI")
    def test_interrupted_replace_preserves_old_key_and_removes_temporary_file(self):
        self.store.save("cn", self.key)
        old = self.store.path.read_bytes()
        with patch.object(credentials.os, "replace", side_effect=OSError):
            with self.assertRaisesRegex(OSError, "无法保存"):
                self.store.save("global", self.key+"-new")
        self.assertEqual(list(self.directory.iterdir()), [self.store.path])
        self.assertEqual(self.store.path.read_bytes(), old)
        self.assertEqual(self.store.get(), ("cn", self.key))

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows DPAPI")
    def test_unreadable_data_has_safe_error_and_can_be_cleared(self):
        self.store.path.write_bytes(b"invalid synthetic credential file")
        with self.assertRaisesRegex(OSError, "无法解密") as call:
            self.store.get()
        self.assertNotIn("synthetic", str(call.exception))
        self.store.clear()
        self.assertIsNone(self.store.get())

    def test_invalid_input_never_creates_files(self):
        for region, key in (("https://invalid.test", self.key), ("cn", ""),
                            ("cn", "a\nb"), ("global", "a b"), ("global", None)):
            with self.subTest(region=region), self.assertRaises(ValueError):
                self.store.save(region, key)
        self.assertEqual(list(self.directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
