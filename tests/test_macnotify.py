import argparse
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("macnotify", ROOT / "macnotify.py")
macnotify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(macnotify)


class TempEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {
            "MACNOTIFY_CONFIG_DIR": str(self.root / "config"),
            "MACNOTIFY_STATE_DIR": str(self.root / "state"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        macnotify.profiles_dir().mkdir(parents=True)

    def write(self, name, text):
        path = macnotify.profiles_dir() / name
        path.write_text(text)
        return path


class ProfileParsingTests(TempEnv):
    def test_toml_profile_with_relative_icon_and_defaults(self):
        (macnotify.profiles_dir() / "warn.png").write_bytes(b"png")
        path = self.write("keep-track.toml", 'display_name = "Keep Track"\nicon = "warn.png"\nsound = "Sosumi"\n')
        p = macnotify.parse_profile(path)
        self.assertEqual(p.display_name, "Keep Track")
        self.assertEqual(p.title, "Keep Track")  # title defaults to display name
        self.assertEqual(p.icon, (macnotify.profiles_dir() / "warn.png").resolve())
        self.assertEqual(p.sound, "Sosumi")
        self.assertEqual(p.app_id, "macnotify-keep-track")
        self.assertFalse(p.break_through_dnd)

    def test_json_profile_and_unknown_field_warning(self):
        path = self.write("ci.json", json.dumps({"title": "CI", "open_url": "https://example.com", "colour": "red"}))
        p = macnotify.parse_profile(path)
        self.assertEqual(p.display_name, "ci")
        self.assertEqual(p.open_url, "https://example.com")
        self.assertIn("unknown field 'colour' ignored", p.warnings)

    def test_invalid_profiles_rejected(self):
        cases = {
            "bad.toml": 'title = 5\n',
            "dnd.toml": 'break_through_dnd = "yes"\n',
            "icon.toml": 'icon = "x.jpg"\n',
            "url.toml": 'open_url = "example.com"\n',
            "syntax.toml": 'title = \n',
            "Upper.toml": 'title = "x"\n',
        }
        for filename, text in cases.items():
            with self.subTest(filename):
                with self.assertRaises(macnotify.ProfileError):
                    macnotify.parse_profile(self.write(filename, text))

    def test_cli_flags_override_profile_defaults(self):
        p = macnotify.parse_profile(self.write("a.toml", 'title = "T"\nsubtitle = "S"\nsound = "Ping"\n'))
        args = argparse.Namespace(title=None, subtitle="", message="hi", sound="Glass", open=None)
        msg = macnotify.build_message(p, args)
        self.assertEqual((msg.title, msg.subtitle, msg.message, msg.sound), ("T", "", "hi", "Glass"))

    def test_profile_add_round_trips(self):
        icon = self.root / "i.png"
        icon.write_bytes(b"png")
        args = macnotify.build_parser().parse_args(
            ["profile", "add", "kt", "--display-name", 'Say "hi"', "--icon", str(icon),
             "--sound", "Sosumi", "--break-through-dnd"])
        with mock.patch("builtins.print"):
            self.assertEqual(args.func(args), 0)
        p = macnotify.load_profile("kt")
        self.assertEqual(p.display_name, 'Say "hi"')
        self.assertTrue(p.break_through_dnd)
        self.assertEqual(p.icon, icon.resolve())


class RebuildOnChangeTests(TempEnv):
    def setUp(self):
        super().setUp()
        self.icon = macnotify.profiles_dir() / "icon.png"
        self.icon.write_bytes(b"v1")
        self.path = self.write("kt.toml", 'icon = "icon.png"\n')

    def profile(self):
        return macnotify.parse_profile(self.path)

    def mark_built(self):
        p = self.profile()
        macnotify.write_state(p, macnotify.profile_hash(p), "/x.app")

    def test_missing_app_needs_rebuild(self):
        self.mark_built()
        self.assertTrue(macnotify.needs_rebuild(self.profile(), {}))

    def test_unchanged_profile_does_not_rebuild(self):
        self.mark_built()
        self.assertFalse(macnotify.needs_rebuild(self.profile(), {"macnotify-kt": {}}))

    def test_icon_change_triggers_rebuild(self):
        self.mark_built()
        self.icon.write_bytes(b"v2")
        self.assertTrue(macnotify.needs_rebuild(self.profile(), {"macnotify-kt": {}}))

    def test_profile_change_triggers_rebuild(self):
        self.mark_built()
        self.path.write_text('icon = "icon.png"\nsound = "Ping"\n')
        self.assertTrue(macnotify.needs_rebuild(self.profile(), {"macnotify-kt": {}}))

    def test_sync_app_calls_grrr_only_when_needed(self):
        calls = []
        installed = {}

        def fake_run(cmd, **kw):
            calls.append(cmd)
            if cmd[1:3] == ["apps", "add"]:
                installed["macnotify-kt"] = {"name": "macnotify-kt", "path": "/apps/kt.app"}
            out = json.dumps(list(installed.values())) if cmd[1:3] == ["apps", "list"] else ""
            return mock.Mock(returncode=0, stdout=out, stderr="")

        with mock.patch.object(macnotify, "run", side_effect=fake_run):
            self.assertTrue(macnotify.sync_app(self.profile(), "grrr"))
            add = [c for c in calls if c[1:3] == ["apps", "add"]]
            self.assertEqual(add, [["grrr", "apps", "add", "--appId", "macnotify-kt",
                                    "--appIcon", str(self.icon.resolve())]])
            self.assertIn(["xattr", "-dr", "com.apple.quarantine", "/apps/kt.app"], calls)
            calls.clear()
            self.assertFalse(macnotify.sync_app(self.profile(), "grrr"))
            self.assertFalse([c for c in calls if c[1:3] == ["apps", "add"]])
            # growlrrr can re-copy a quarantined binary into an existing app at any
            # time, so the flag is cleared on every send even without a rebuild.
            self.assertIn(["xattr", "-dr", "com.apple.quarantine", "/apps/kt.app"], calls)


class SendTests(TempEnv):
    def setUp(self):
        super().setUp()
        self.p = macnotify.parse_profile(self.write("kt.toml", 'sound = "Sosumi"\n'))
        self.msg = macnotify.Message("T", "", 'say "x"', "Sosumi", "https://example.com")

    def test_missing_grrr_fails_without_sending(self):
        with mock.patch.object(macnotify, "grrr_bin", return_value=None), \
             mock.patch.object(macnotify, "run") as run, mock.patch("sys.stderr"):
            self.assertEqual(macnotify.send(self.p, self.msg), macnotify.EXIT_FAILED)
        run.assert_not_called()

    def test_grrr_failure_fails_without_sending_anything_else(self):
        ran = []

        def fake_run(cmd, **kw):
            ran.append(cmd)
            return mock.Mock(returncode=1, stdout="", stderr="boom")

        with mock.patch.object(macnotify, "grrr_bin", return_value="grrr"), \
             mock.patch.object(macnotify, "sync_app"), \
             mock.patch.object(macnotify, "run", side_effect=fake_run), mock.patch("sys.stderr"):
            self.assertEqual(macnotify.send(self.p, self.msg), macnotify.EXIT_FAILED)
        self.assertEqual([c[:2] for c in ran], [["grrr", "send"]])

    def test_grrr_send_command(self):
        cmd = macnotify.grrr_send_cmd("grrr", self.p, self.msg)
        self.assertEqual(cmd, ["grrr", "send", "--appId", "macnotify-kt", "--title", "T",
                               "--sound", "Sosumi", "--open", "https://example.com", "--", 'say "x"'])


if __name__ == "__main__":
    unittest.main()
