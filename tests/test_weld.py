"""Planted-fixture tests for state, classes, guards, and shadow mode.

Run:  python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from weld import diskpolicy, inspect as inspect_mod, clear, state


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="weld-test-")
        self.home = os.path.join(self.tmp, "weldhome")
        os.makedirs(self.home)
        os.makedirs(os.path.join(self.home, "recipes"))

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.tmp], check=False)


class TestAtomicState(Fixture):
    def test_state_round_trip(self):
        sensed = {"ts": "2026-01-01T00:00:00Z", "host": {},
                  "storage": {}, "memory": {}, "load": {}}
        state.write_state(self.home, sensed)
        back = state.read_state(self.home)
        self.assertEqual(back["sense"]["ts"], sensed["ts"])
        self.assertEqual(back["schema"], "weld/1")


class TestAllocated(Fixture):
    def test_sparse_counts_allocated_not_apparent(self):
        path = os.path.join(self.tmp, "sparse.bin")
        with open(path, "wb") as fh:
            fh.write(b"\0" * 4096)
            fh.seek(512 * 1024 * 1024)
            fh.write(b"\0" * 4096)
        st = os.lstat(path)
        self.assertGreater(st.st_size, 500 * 1024 * 1024)
        self.assertLess(st.st_blocks * 512, 1024 * 1024)


class TestInspectClasses(Fixture):
    def test_records_class(self):
        folder = os.path.join(self.tmp, "notes")
        os.makedirs(folder)
        with open(os.path.join(folder, "a.md"), "w") as fh:
            fh.write("hello\n")
        old = time.time() - 30 * 86400
        os.utime(os.path.join(folder, "a.md"), (old, old))
        row = inspect_mod.classify(folder,
                                   os.path.join(self.home, "recipes"))
        self.assertEqual(row["class"], "keep-written")

    def test_cache_class(self):
        folder = os.path.join(self.tmp, "downloads-cache")
        os.makedirs(folder)
        with open(os.path.join(folder, "x.bin"), "wb") as fh:
            fh.write(b"x" * 100000)
        old = time.time() - 30 * 86400
        os.utime(os.path.join(folder, "x.bin"), (old, old))
        row = inspect_mod.classify(folder,
                                   os.path.join(self.home, "recipes"))
        self.assertEqual(row["class"], "reacquirable")

    def test_unknown_without_recipe(self):
        folder = os.path.join(self.tmp, "mystery-build")
        os.makedirs(folder)
        with open(os.path.join(folder, "blob.bin"), "wb") as fh:
            fh.write(b"y" * 100000)
        old = time.time() - 30 * 86400
        os.utime(os.path.join(folder, "blob.bin"), (old, old))
        row = inspect_mod.classify(folder,
                                   os.path.join(self.home, "recipes"))
        # 'build' in the name is a stale shape, but with no git origin
        # and no environment to freeze, no recipe can be proven.
        self.assertEqual(row["class"], "unknown")


class TestClearGuards(Fixture):
    def test_root_refused(self):
        result = clear.emergency_clear("/", os.path.join(self.home,
                                       "recipes"), self.home)
        self.assertEqual(result["refused"], "root-protected")

    def test_no_emergency_no_clear(self):
        roomy_base = tempfile.mkdtemp(
            prefix="weld-roomy-", dir=os.path.expanduser("~"))
        self.addCleanup(lambda: subprocess.run(
            ["rm", "-rf", roomy_base], check=False))
        folder = os.path.join(roomy_base, "roomy")
        os.makedirs(folder)
        result = clear.emergency_clear(folder,
                                       os.path.join(self.home, "recipes"),
                                       self.home)
        self.assertEqual(result["refused"], "emergency-not-present")


class TestDiskPolicyShape(Fixture):
    def test_shadow_records_and_removes_nothing(self):
        # A real candidate: measured whole, reclaimable, unheld, and
        # wanted by the pass. Shadow mode must record it and keep it.
        plant = os.path.join(self.tmp, "plant.bin")
        with open(plant, "wb") as fh:
            fh.write(b"x" * 100000)
        actions = []
        gained = diskpolicy._clear_from([plant], set(), actions,
                                        live=False, need_bytes=10 ** 9,
                                        label="tmp")
        self.assertGreater(gained, 0)
        self.assertEqual([a["path"] for a in actions], [plant])
        self.assertTrue(os.path.exists(plant))


if __name__ == "__main__":
    unittest.main()
