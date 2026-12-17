import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from google_node_scanner import settings as s

class Settings(unittest.TestCase):
    def setUp(self):
        self._t=tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.path=Path(self._t.name)/"settings-v0.5.json"
        p=patch.object(s,"settings_path",return_value=str(self.path))
        p.start()
        self.addCleanup(p.stop)
        p=patch.dict(s._SESSION,{"controller_secret":"","auto_switch":False})
        p.start()
        self.addCleanup(p.stop)

    def test_initial_defaults(self):
        self.assertFalse(s.load_settings()["auto_switch"])
        self.assertEqual(s.load_settings()["theme"],"system")

    def test_persist_without_secret_or_auto_policy(self):
        self.assertTrue(s.save_settings({"theme":"dark","workers":12,"controller_secret":"mock-token","auto_switch":True}))
        raw=json.loads(self.path.read_text(encoding="utf8"))
        self.assertEqual((raw["theme"],raw["workers"]),("dark",8))
        self.assertNotIn("controller_secret",raw)
        self.assertNotIn("auto_switch",raw)
        self.assertTrue(s.load_settings()["auto_switch"])
        self.assertEqual(s.load_settings()["controller_secret"],"mock-token")

    def test_invalid_preferences_do_not_restore_permissions(self):
        self.path.write_text('{"auto_switch":true,"controller_secret":"legacy","theme":[],"workers":"NaN","port":[]}',encoding="utf8")
        state=s.load_settings()
        self.assertEqual((state["theme"],state["workers"],state["port"]),("system",4,""))
        self.assertFalse(state["auto_switch"])
        self.assertEqual(state["controller_secret"],"")

    def test_failed_replace_keeps_old_preferences(self):
        self.assertTrue(s.save_settings({"theme":"dark"}))
        with patch.object(s.os,"replace",side_effect=OSError):
            self.assertFalse(s.save_settings({"theme":"light"}))
        self.assertEqual(s.load_settings()["theme"],"dark")
        self.assertEqual(list(self.path.parent.glob(".settings-*.tmp")),[])

if __name__=="__main__":
    unittest.main()
