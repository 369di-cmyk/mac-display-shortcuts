import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("display_shortcuts", ROOT / "src" / "display_shortcuts.py")
ds = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(ds)


def make_display(
    did: int,
    name: str,
    uuid: str,
    vendor: int,
    model: int,
    serial: int,
    *,
    main: bool = False,
    online: bool = True,
    width: int = 1920,
    height: int = 1080,
    hz: int = 60,
    depth: int = 8,
    scaling: bool = True,
    x: int = 0,
    y: int = 0,
    rotation: int = 0,
):
    return {
        "id": did,
        "name": name,
        "uuid": uuid if online else "",
        "_real_uuid": uuid,
        "vendor": vendor,
        "model": model,
        "serial": serial,
        "builtin": False,
        "online": int(online),
        "active": int(online),
        "main": int(main),
        "mirror_of": 0,
        "width": width if online else 1,
        "height": height if online else 1,
        "_target_width": width,
        "_target_height": height,
        "hz": hz if online else 0,
        "_target_hz": hz,
        "depth": depth if online else 0,
        "_target_depth": depth,
        "scaling": int(scaling) if online else 0,
        "_target_scaling": int(scaling),
        "x": x,
        "y": y,
        "rotation": rotation if online else 0,
        "_target_rotation": rotation,
    }


class FakeBackend:
    def __init__(self, displays):
        self.displays = [dict(d) for d in displays]
        self.calls = []
        self.stuck = False
        self.fail_batch_1001_once = False
        self.wake_scrambled_layout = False

    def inventory(self, candidates=None):
        return [
            {k: v for k, v in d.items() if not k.startswith("_")}
            for d in self.displays
        ]

    def configure(self, enable, targets):
        ids = [t["id"] for t in targets]
        self.calls.append(("configure", bool(enable), ids))
        if enable and self.fail_batch_1001_once and len(ids) > 1:
            self.fail_batch_1001_once = False
            raise ds.Failure("组件返回错误 6：Commit display configuration failed: 1001")
        if self.stuck:
            return
        for d in self.displays:
            if d["id"] in ids:
                if d["main"]:
                    raise ds.Failure("Refusing to toggle main display")
                d["online"] = int(enable)
                d["active"] = int(enable)
                if enable:
                    d["uuid"] = d["_real_uuid"]
                    if self.wake_scrambled_layout:
                        d["width"] = 1280
                        d["height"] = 720
                        d["hz"] = 60
                        d["scaling"] = 1
                        d["x"] = 999
                        d["y"] = 999
                        d["rotation"] = 0
                    else:
                        d["width"] = d["_target_width"]
                        d["height"] = d["_target_height"]
                        d["hz"] = d["_target_hz"]
                        d["depth"] = d["_target_depth"]
                        d["scaling"] = d["_target_scaling"]
                        d["rotation"] = d["_target_rotation"]
                else:
                    d["uuid"] = ""
                    d["width"] = 1
                    d["height"] = 1
                    d["hz"] = 0

    def layout(self, pairs):
        self.calls.append(("layout", [d["id"] for _, d in pairs]))
        for p, live_d in pairs:
            for d in self.displays:
                if d["id"] == live_d["id"]:
                    d["width"] = p["width"]
                    d["height"] = p["height"]
                    d["hz"] = p["hz"]
                    d["depth"] = p["depth"]
                    d["scaling"] = int(p["scaling"])
                    d["x"] = p["x"]
                    d["y"] = p["y"]
                    d["rotation"] = p["rotation"]


class UniversalDisplayShortcutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.three_displays = [
            make_display(1, "Main 4K", "UUID-MAIN", 1001, 2001, 100001, main=True, x=0, y=0, hz=60),
            make_display(2, "Portable 144Hz", "UUID-NEW", 1002, 2002, 200002, width=1600, height=900, hz=144, x=430, y=1080),
            make_display(3, "Side 4K", "UUID-RIGHT", 1003, 2003, 300003, x=1920, y=0, hz=60),
        ]
        self.backend = FakeBackend(self.three_displays)

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, action: str) -> str:
        return ds.run(action, self.base, self.backend, timeout=0)

    def test_zero_config_first_disable_and_restore(self):
        """Works out of the box with no pre-existing profile.json (preserves 144Hz & coordinates)."""
        msg1 = self.act("disable")
        self.assertIn("已关闭 2 台副屏", msg1)
        self.assertTrue((self.base / "profile.json").exists())
        self.assertTrue((self.base / "disabled_state.json").exists())
        saved = ds.load_profile(self.base)
        self.assertEqual(len(saved), 3)
        hz_by_name = {e["name"]: e["hz"] for e in saved}
        self.assertEqual(hz_by_name["Portable 144Hz"], 144)

        # Even if macOS scrambles mode/origin on wake, restore brings back exact 1600x900@144Hz.
        self.backend.wake_scrambled_layout = True
        msg2 = self.act("restore")
        self.assertIn("3 台显示器均已上线", msg2)
        inv = {d["name"]: d for d in self.backend.inventory()}
        self.assertEqual(inv["Portable 144Hz"]["width"], 1600)
        self.assertEqual(inv["Portable 144Hz"]["hz"], 144)
        self.assertEqual(inv["Portable 144Hz"]["x"], 430)

    def test_monitor_replacement_on_disable_auto_updates_profile(self):
        """Regression test for user bug: replacing a monitor while online updates profile instead of failing."""
        # Start with legacy v2 profile containing old TYPE C monitor.
        legacy_profile = {
            "version": 2,
            "displays": [
                {"name": "Main 4K", "uuid": "UUID-MAIN", "vendor": 1001, "model": 2001, "serial": 100001, "main": True, "width": 1920, "height": 1080, "x": 0, "y": 0, "rotation": 0},
                {"name": "Side 4K", "uuid": "UUID-RIGHT", "vendor": 1003, "model": 2003, "serial": 300003, "main": False, "width": 1920, "height": 1080, "x": 1920, "y": 0, "rotation": 0},
                {"name": "Old Portable", "uuid": "UUID-OLD", "vendor": 1009, "model": 2009, "serial": 1, "main": False, "width": 1024, "height": 768, "x": 430, "y": 1080, "rotation": 180},
            ],
        }
        (self.base / "profile.json").write_text(json.dumps(legacy_profile), encoding="utf-8")

        # User swapped Old Portable -> Portable 144Hz and clicks 仅主显示器 (disable).
        msg = self.act("disable")
        self.assertIn("已关闭 2 台副屏", msg)
        updated = ds.load_profile(self.base)
        names = [e["name"] for e in updated]
        self.assertIn("Portable 144Hz", names)
        self.assertNotIn("Old Portable", names)

        # Next restore restores the new 3-display layout cleanly.
        msg_restore = self.act("restore")
        self.assertIn("3 台显示器均已上线", msg_restore)

    def test_monitor_replacement_on_restore_auto_updates_profile(self):
        """Replacing a monitor and clicking Restore directly updates profile cleanly."""
        self.act("save")
        # Replace display 2 with a 4K Dell monitor while online.
        self.backend.displays[1] = make_display(
            9, "DELL U2723QE", "UUID-DELL", 4268, 16700, 999888, width=2560, height=1440, hz=60, x=-2560, y=0
        )
        msg = self.act("restore")
        self.assertIn("检测到新显示器组合", msg)
        names = [e["name"] for e in ds.load_profile(self.base)]
        self.assertIn("DELL U2723QE", names)
        self.assertNotIn("Portable 144Hz", names)

    def test_works_with_two_or_four_displays(self):
        """Works universally with 2 displays (laptop + 1 external) or 4 displays."""
        two = FakeBackend(self.three_displays[:2])
        ds.run("disable", self.base, two, timeout=0)
        self.assertEqual(len(ds.load_profile(self.base)), 2)
        self.assertIn("2 台显示器均已上线", ds.run("restore", self.base, two, timeout=0))

        four_list = list(self.three_displays) + [
            make_display(4, "Top Studio", "UUID-TOP", 1111, 2222, 3333, x=0, y=-1080)
        ]
        four = FakeBackend(four_list)
        ds.run("disable", self.base, four, timeout=0)
        self.assertEqual(len(ds.load_profile(self.base)), 4)
        self.assertIn("4 台显示器均已上线", ds.run("restore", self.base, four, timeout=0))

    def test_repeat_disable_is_idempotent_and_preserves_profile(self):
        self.act("disable")
        profile_before = (self.base / "profile.json").read_bytes()
        state_before = (self.base / "disabled_state.json").read_bytes()
        msg = self.act("disable")
        self.assertIn("当前已仅主屏", msg)
        self.assertEqual(profile_before, (self.base / "profile.json").read_bytes())
        self.assertEqual(state_before, (self.base / "disabled_state.json").read_bytes())
        self.assertEqual(len(self.backend.calls), 1)

    def test_repeat_restore_skips_redundant_switches(self):
        self.act("disable")
        self.act("restore")
        calls_after_first = len(self.backend.calls)
        self.act("restore")
        self.assertEqual(len(self.backend.calls), calls_after_first)

    def test_stale_numeric_id_never_trusted(self):
        self.act("disable")
        # macOS reassigns display ID 2 -> 77 while offline.
        self.backend.displays[1]["id"] = 77
        self.act("restore")
        enable_calls = [c for c in self.backend.calls if c[0] == "configure" and c[1] is True]
        self.assertIn(77, enable_calls[-1][2])
        self.assertNotIn(2, enable_calls[-1][2])

    def test_port_change_uuid_change_tolerated_when_hardware_matches(self):
        """Moving the exact same monitor to another USB-C/HDMI port updates UUID instead of failing."""
        self.act("disable")
        self.backend.displays[1]["_real_uuid"] = "UUID-MOVED-PORT"
        msg = self.act("restore")
        self.assertIn("3 台显示器均已上线", msg)
        saved_uuids = {e["name"]: e["uuid"] for e in ds.load_profile(self.base)}
        self.assertEqual(saved_uuids["Portable 144Hz"], "UUID-MOVED-PORT")

    def test_identical_dual_unserialized_monitors_supported(self):
        """Supports two identical monitors that both report serial=0 in EDID."""
        dual_same = [
            make_display(1, "MacBook Built-in", "UUID-MBP", 1552, 41000, 0, main=True, x=0, y=0),
            make_display(2, "Generic 4K", "UUID-PORT-A", 9999, 8888, 0, x=-1920, y=0),
            make_display(3, "Generic 4K", "UUID-PORT-B", 9999, 8888, 0, x=1920, y=0),
        ]
        self.backend = FakeBackend(dual_same)
        self.act("disable")
        self.backend.wake_scrambled_layout = True
        msg = self.act("restore")
        self.assertIn("3 台显示器均已上线", msg)
        xs = sorted(d["x"] for d in self.backend.inventory())
        self.assertEqual(xs, [-1920, 0, 1920])

    def test_disconnected_monitor_wakes_remaining_and_preserves_profile(self):
        """If one secondary monitor lost power overnight, wake the remaining one without deleting profile."""
        self.act("disable")
        # Unplug display 3 overnight.
        self.backend.displays.pop(2)
        with self.assertRaisesRegex(ds.Failure, "Side 4K"):
            self.act("restore")
        # Display 2 still woke up, and profile still remembers all 3 displays!
        self.assertEqual(self.backend.displays[1]["online"], 1)
        self.assertEqual(len(ds.load_profile(self.base)), 3)

    def test_error_1001_batch_fallback_enables_individually(self):
        self.act("disable")
        self.backend.fail_batch_1001_once = True
        msg = self.act("restore")
        self.assertIn("3 台显示器均已上线", msg)

    def test_corrupt_state_fails_closed(self):
        (self.base / "disabled_state.json").write_text("{corrupt-json", encoding="utf-8")
        with self.assertRaisesRegex(ds.Failure, "格式错误"):
            self.act("restore")
        self.assertEqual(self.backend.calls, [])

    def test_changed_main_display_refused_on_restore(self):
        self.act("save")
        self.backend.displays[0]["main"] = 0
        self.backend.displays[1]["main"] = 1
        with self.assertRaisesRegex(ds.Failure, "主屏"):
            self.act("restore")

    def test_timeout_preserves_state_and_skips_layout(self):
        self.act("disable")
        self.backend.stuck = True
        with self.assertRaisesRegex(ds.Failure, "超时"):
            self.act("restore")
        self.assertFalse(any(c[0] == "layout" for c in self.backend.calls))

    def test_toggle_switches_between_modes(self):
        self.assertIn("已关闭 2 台副屏", self.act("toggle"))
        self.assertIn("3 台显示器均已上线", self.act("toggle"))

    def test_atomic_write_failure_leaves_existing_files_intact(self):
        self.act("save")
        before = (self.base / "profile.json").read_bytes()
        with patch.object(ds.os, "replace", side_effect=OSError("simulated disk error")):
            with self.assertRaises(OSError):
                self.act("disable")
        self.assertEqual(before, (self.base / "profile.json").read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
