#!/usr/bin/env python3
"""Exercise checkpoint failure/resume semantics without compiling dependencies."""

import hashlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location(
    "official_stack", Path(__file__).resolve().parents[1] / "build-official-stack.py")
stack = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = stack
SPEC.loader.exec_module(stack)


class RecipeParsing(unittest.TestCase):
    def test_heredoc_is_not_a_package_boundary(self):
        source = """#!/bin/bash
# tools to build tools
src one-1 tar.gz https://example.test/one.tar.gz
cat << EOF
src not-a-stage tar.gz https://example.test/fake.tar.gz
EOF
download two.h https://example.test/two.h
cp two.h someplace
# fix-up circular dependency.
echo complete
"""
        prelude, stages = stack.split_stages(source)
        self.assertEqual(len(stages), 3)
        self.assertEqual(stages[0].source_filename, "one-1.tar.gz")
        self.assertIn("src not-a-stage", stages[0].body)
        self.assertEqual(stages[1].source_filename, "two.h")
        self.assertIsNone(stages[2].source_filename)

    def test_git_suffix_and_mislabeled_compression_are_preserved(self):
        self.assertEqual(stack.literal_source(
            "src libsndfile-1.1.0 tar.xz https://example.test/archive -41-gd8503a66")[0],
            "libsndfile-1.1.0-41-gd8503a66.tar.xz")
        self.assertEqual(stack.literal_source(
            "src libxml2-2.9.14 tar.gz https://example.test/libxml2.tar.xz")[0],
            "libxml2-2.9.14.tar.gz")

    def test_recipe_edit_invalidates_only_that_stage_and_dependants(self):
        stages = [stack.Stage("001-one", "true"), stack.Stage("002-two", "true"),
                  stack.Stage("003-three", "true")]
        old = stack.stage_plan(stages, "toolchain", {})
        stages[1] = stack.Stage("002-two", "printf repaired")
        new = stack.stage_plan(stages, "toolchain", {})
        self.assertEqual(old[0]["digest"], new[0]["digest"])
        self.assertNotEqual(old[1]["digest"], new[1]["digest"])
        self.assertNotEqual(old[2]["digest"], new[2]["digest"])
        changed_toolchain = stack.stage_plan(stages, "other-toolchain", {})
        self.assertNotEqual(new[0]["digest"], changed_toolchain[0]["digest"])


class CheckpointExecution(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "checkpoints").mkdir()
        self.env = dict(os.environ, KM_CHECKPOINTS=str(self.root / "checkpoints"),
                        EVENTS=str(self.root / "events"), ALLOW=str(self.root / "allow"))

    def tearDown(self):
        self.temp.cleanup()

    def run_stages(self, stages):
        plan = stack.stage_plan(stages, "same-toolchain", {})
        script = stack.render_script("#!/bin/bash\n" + stack.STAGE_HELPERS, stages, plan)
        return subprocess.run(["bash"], input=script, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def test_failed_final_and_list_is_never_checkpointed_and_resume_keeps_python(self):
        stages = [
            stack.Stage("001-one", 'printf "one\\n" >> "$EVENTS"\nPYVERS=2.7\n'),
            stack.Stage("002-two", 'test "$PYVERS" = 2.7\ntest -f "$ALLOW" && printf "two\\n" >> "$EVENTS"\n'),
            stack.Stage("003-three", 'printf "three\\n" >> "$EVENTS"\n'),
        ]
        first = self.run_stages(stages)
        self.assertNotEqual(first.returncode, 0, first.stdout)
        self.assertTrue((self.root / "checkpoints/001-one.done").exists())
        self.assertFalse((self.root / "checkpoints/002-two.done").exists())
        self.assertFalse((self.root / "checkpoints/003-three.done").exists())
        (self.root / "allow").touch()
        resumed = self.run_stages(stages)
        self.assertEqual(resumed.returncode, 0, resumed.stdout)
        self.assertIn("KM_STAGE RESUME 001-one", resumed.stdout)
        self.assertEqual((self.root / "events").read_text().splitlines(), ["one", "two", "three"])
        self.assertEqual(self.run_stages(stages).returncode, 0)
        self.assertEqual((self.root / "events").read_text().splitlines(), ["one", "two", "three"])

    def test_failure_in_middle_of_stage_stops_before_later_commands(self):
        result = self.run_stages([stack.Stage("001-bad", 'false\nprintf "wrong\\n" >> "$EVENTS"\n')])
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse((self.root / "events").exists())
        self.assertFalse((self.root / "checkpoints/001-bad.done").exists())

    def test_corrected_stage_reruns_its_dependants_but_not_completed_predecessor(self):
        stages = [stack.Stage("001-one", 'printf "one\\n" >> "$EVENTS"\n'),
                  stack.Stage("002-two", 'printf "old\\n" >> "$EVENTS"\n'),
                  stack.Stage("003-three", 'printf "three\\n" >> "$EVENTS"\n')]
        self.assertEqual(self.run_stages(stages).returncode, 0)
        stages[1] = stack.Stage("002-two", 'printf "fixed\\n" >> "$EVENTS"\n')
        result = self.run_stages(stages)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual((self.root / "events").read_text().splitlines(),
                         ["one", "old", "three", "fixed", "three"])


class VerifiedInputs(unittest.TestCase):
    def test_corrupt_cached_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)
            path = cache / "ladspa.h"
            expected = b"real header"
            path.write_bytes(b"fake header")
            manifest = {"ladspa.h": {"size": len(expected), "sha256": hashlib.sha256(expected).hexdigest()}}
            with self.assertRaises(stack.BuildError):
                stack.verify_cache(cache, manifest)

    def test_traversing_archive_is_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "unsafe.tar.gz"
            with tarfile.open(path, "w:gz") as archive:
                member = tarfile.TarInfo("../../outside")
                member.size = 1
                archive.addfile(member, io.BytesIO(b"x"))
            with self.assertRaises(stack.BuildError):
                stack.validate_archive(path)


if __name__ == "__main__":
    unittest.main()
