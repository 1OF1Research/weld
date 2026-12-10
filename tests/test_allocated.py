import os
import subprocess as _sp
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from weld import clear as clear_mod, diskpolicy, inspect as inspect_mod

MiB = 1024 ** 2

def alloc(path):
    return os.lstat(path).st_blocks * 512

class AllocatedFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="weld-allocated-")
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name

    def dense(self, path, mib):
        with open(path, "wb") as fh:
            for _ in range(mib):
                fh.write(os.urandom(MiB))
            fh.flush(); os.fsync(fh.fileno())

class TestAllocatedBytes(AllocatedFixture):
    def test_sparse_tree_exact(self):
        tree = os.path.join(self.base, "sparse"); os.mkdir(tree)
        path = os.path.join(tree, "s.bin")
        with open(path, "wb") as fh:
            fh.write(os.urandom(MiB)); fh.truncate(512 * MiB)
            fh.flush(); os.fsync(fh.fileno())
        want = alloc(tree) + alloc(path)
        self.assertEqual(inspect_mod.allocated(tree), want)
        self.assertEqual(diskpolicy._size(tree), want)
        self.assertLess(want, 8 * MiB)

    def test_fully_sparse_zero_blocks_not_length(self):
        tree = os.path.join(self.base, "empty-sparse"); os.mkdir(tree)
        path = os.path.join(tree, "s.bin")
        with open(path, "wb") as fh:
            fh.truncate(512 * MiB)
        self.assertEqual(diskpolicy._size(tree), alloc(tree) + alloc(path))
        self.assertLess(diskpolicy._size(tree), MiB)

    def test_dense_hardlink_symlink(self):
        tree = os.path.join(self.base, "dense"); os.mkdir(tree)
        path = os.path.join(tree, "a.bin"); self.dense(path, 4)
        os.link(path, os.path.join(tree, "b.bin"))
        want = alloc(tree) + alloc(path)
        self.assertEqual(inspect_mod.allocated(tree), want)
        self.assertEqual(diskpolicy._size(tree), want)
        links = os.path.join(self.base, "links"); os.mkdir(links)
        link = os.path.join(links, "link"); os.symlink(path, link)
        want = alloc(links) + alloc(link)
        self.assertEqual(inspect_mod.allocated(links), want)
        self.assertEqual(diskpolicy._size(links), want)

    def test_missing_is_unmeasured_and_unknown(self):
        missing = os.path.join(self.base, "missing")
        self.assertIsNone(inspect_mod.allocated(missing))
        row = inspect_mod.classify(missing, os.path.join(self.base, "recipes"))
        self.assertEqual(row["class"], "unknown")
        self.assertIsNone(row["alloc_bytes"])

    def test_partial_du_is_unmeasured(self):
        done = mock.Mock(returncode=1, stdout="123\t/tree\n")
        with mock.patch.object(inspect_mod.subprocess, "run", return_value=done):
            self.assertIsNone(inspect_mod.allocated("/tree"))

if __name__ == "__main__":
    unittest.main()


class TestFailClosed(AllocatedFixture):
    def _unreadable(self):
        tree = os.path.join(self.base, "tree"); os.mkdir(tree)
        nested = os.path.join(tree, "nested"); os.mkdir(nested)
        self.dense(os.path.join(nested, "a.bin"), 1)
        real = os.scandir
        def guarded(path):
            if path == nested:
                raise PermissionError(path)
            return real(path)
        return tree, guarded

    def test_unreadable_nested_is_unmeasured_and_never_removed(self):
        tree, guarded = self._unreadable()
        with mock.patch.object(diskpolicy.os, "scandir", guarded):
            self.assertIsNone(diskpolicy._size(tree))
            actions = []
            gained = diskpolicy._clear_from([tree], set(), actions,
                                            True, 10 ** 9, "tmp")
        self.assertEqual((gained, actions), (0, []))
        self.assertTrue(os.path.isdir(tree))

    def test_zero_candidate_never_removed(self):
        path = os.path.join(self.base, "sparse.bin")
        with open(path, "wb") as fh:
            fh.truncate(512 * MiB)
        if alloc(path) != 0:
            self.skipTest("filesystem allocates a sparse file")
        actions = []
        self.assertEqual(diskpolicy._clear_from(
            [path], set(), actions, True, 10 ** 9, "tmp"), 0)
        self.assertTrue(os.path.exists(path)); self.assertEqual(actions, [])

    def test_hardlink_outside_and_across_not_credited(self):
        one = os.path.join(self.base, "one"); os.mkdir(one)
        two = os.path.join(self.base, "two"); os.mkdir(two)
        path = os.path.join(one, "a.bin"); self.dense(path, 2)
        os.link(path, os.path.join(two, "b.bin"))
        self.assertEqual(diskpolicy._size(one), alloc(one) + alloc(path))
        self.assertEqual(diskpolicy._measure(one)[1], alloc(one))
        actions = []
        gained = diskpolicy._clear_from([one, two], set(), actions,
                                        False, 10 ** 9, "tmp")
        self.assertEqual(gained, alloc(one) + alloc(two))

    def test_changed_or_unmeasured_on_recheck_never_removed(self):
        tree = os.path.join(self.base, "cache"); os.mkdir(tree)
        self.dense(os.path.join(tree, "a.bin"), 1)
        first = diskpolicy._measure(tree)
        for fresh in (None, (first[0] + 512, first[1] + 512, first[2]),
                      (first[0], first[1], (first[2][0], first[2][1] + 1))):
            with mock.patch.object(diskpolicy, "_measure",
                                   side_effect=[first, fresh]):
                self.assertEqual(diskpolicy._clear_from(
                    [tree], set(), [], True, 10 ** 9, "tmp"), 0)
            self.assertTrue(os.path.isdir(tree))

    def test_root_symlink_priced_as_itself(self):
        tree = os.path.join(self.base, "real"); os.mkdir(tree)
        self.dense(os.path.join(tree, "a.bin"), 2)
        link = os.path.join(self.base, "link"); os.symlink(tree, link)
        self.assertEqual(diskpolicy._size(link), alloc(link))

    def test_du_timeout_and_error_unmeasured(self):
        for err in (_sp.TimeoutExpired("du", 120), OSError("no du")):
            with mock.patch.object(inspect_mod.subprocess, "run",
                                   side_effect=err):
                self.assertIsNone(inspect_mod.allocated("/tree"))

    def test_clear_fresh_large_or_unmeasured_refused(self):
        folder = os.path.join(self.base, "folder"); os.mkdir(folder)
        path = os.path.join(folder, "downloads-cache"); os.mkdir(path)
        row = {"path": path, "alloc_bytes": 4096,
               "class": "reacquirable", "reason": "planted"}
        for fresh in (clear_mod.LARGE_ITEM + 1, None, 0):
            again = dict(row, alloc_bytes=fresh)
            with mock.patch.object(inspect_mod, "inspect",
                                   return_value=[row]), \
                 mock.patch.object(clear_mod, "classify",
                                   return_value=again):
                out = clear_mod.emergency_clear(
                    folder, self.base, os.path.join(self.base, "home"),
                    need_bytes=10 ** 18, live=True)
            self.assertEqual(out["actions"], [])
            self.assertEqual(len(out["refused"]), 1)
            self.assertTrue(os.path.isdir(path))

    def test_proven_candidate_still_clears(self):
        tree = os.path.join(self.base, "cache"); os.mkdir(tree)
        self.dense(os.path.join(tree, "a.bin"), 1)
        want = diskpolicy._measure(tree)[1]; actions = []
        self.assertEqual(diskpolicy._clear_from(
            [tree], set(), actions, True, 10 ** 9, "tmp"), want)
        self.assertFalse(os.path.exists(tree))
        self.assertEqual(actions[0]["bytes"], want)
