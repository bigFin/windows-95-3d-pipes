#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for tools/patch_wine_state_observer.py.

Every test works on text or on synthetic C. Nothing builds Wine, touches an
installed Wine, or runs the original program. The host C compiler is used twice:
to compile the generated record program, and (when a real tree is available) to
syntax-check the patched ``unix_thunks.c`` against the pinned includes.

Run with:

    python3 tools/test_patch_wine_state_observer.py -v

Tests that need a real Wine tree are skipped unless WINE110_TREE names an
extracted Wine 11.0 release tree, for example:

    WINE110_TREE=/tmp/opencode/wine-db11d0fe... python3 tools/test_patch_wine_state_observer.py -v
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import patch_wine_state_observer as gen  # noqa: E402


def synthetic_thunks() -> str:
    """A stand-in tree with the two glFlush thunks in their pinned shape.

    The anchor text comes from the generator's own table, so it is byte-exact.
    """
    bodies = []
    for name, statement, _call in gen.THUNK_HOOKS:
        wow64 = name.startswith("wow64_")
        teb = "teb" if wow64 else "params->teb"
        if wow64:
            prologue = ("    struct\n    {\n        PTR32 teb;\n    } *params = args;\n"
                        "    TEB *teb = get_teb64( params->teb );\n")
        else:
            prologue = "    struct glFlush_params *params = args;\n"
        tail = ("    set_context_attribute( %s, -1 /* unsupported */, NULL, 0 );\n"
                "    return STATUS_SUCCESS;\n" % teb)
        bodies.append("static NTSTATUS %s( void *args )\n{\n%s%s%s}\n\n"
                      % (name, prologue, statement, tail))
    return (
        "#include <stdarg.h>\n\n#include \"wine/debug.h\"\n\n"
        "WINE_DEFAULT_DEBUG_CHANNEL(opengl);\n\n"
        + "".join(bodies)
        + "struct opengl_funcs null_opengl_funcs;\n"
    )


class GenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original = synthetic_thunks()

    def build(self) -> str:
        return gen.build_patched_texts({gen.TARGET_PATH: self.original})[gen.TARGET_PATH]

    def test_only_the_target_file_changes(self) -> None:
        patched = gen.build_patched_texts({gen.TARGET_PATH: self.original})
        self.assertEqual(set(patched), {gen.TARGET_PATH})

    def test_both_flush_thunks_get_exactly_one_call(self) -> None:
        patched = self.build()
        self.assertEqual(patched.count("observer_on_flush( "), 4)  # decl, 2 calls, definition
        for name, _statement, call in gen.THUNK_HOOKS:
            body = _extract_function(patched, name)
            self.assertEqual(body.count(call.strip()), 1, f"{name} does not call once")

    def test_call_is_after_set_context_attribute(self) -> None:
        patched = self.build()
        for name, _statement, _call in gen.THUNK_HOOKS:
            body = _extract_function(patched, name)
            self.assertLess(body.index("set_context_attribute"),
                            body.index("observer_on_flush"))

    def test_forward_declaration_precedes_calls(self) -> None:
        patched = self.build()
        decl = patched.index("static void observer_on_flush( TEB *teb );")
        first_call = patched.index("    observer_on_flush(")
        self.assertLess(decl, first_call)

    def test_definition_references_null_table_only_after_it_is_declared(self) -> None:
        patched = self.build()
        self.assertLess(patched.index("\nstruct opengl_funcs null_opengl_funcs"),
                        patched.index("static void observer_on_flush( TEB *teb )\n{"))

    def test_no_removed_sites_remain(self) -> None:
        # The reduced scope must not hook call lists, draws, finish, or swap.
        patched = self.build()
        for banned in ("OBSERVER_SITE_CALL_LIST", "OBSERVER_SITE_DRAW_ARRAYS",
                       "OBSERVER_SITE_DRAW_ELEMENTS", "OBSERVER_SITE_GL_FINISH",
                       "OBSERVER_SITE_SWAP_BUFFERS", "p_glIsList",
                       "GL_TEXTURE_BINDING", "observer_verdict"):
            self.assertNotIn(banned, patched, banned)

    def test_no_unsupported_or_bogus_gl_calls(self) -> None:
        # Only the legal compatibility-profile query set is used.
        patched = self.build()
        queries = re.findall(r"funcs->(p_gl\w+)\(", patched)
        self.assertEqual(sorted(set(queries)),
                         sorted({"p_glGetFloatv", "p_glGetIntegerv",
                                 "p_glGetLightfv", "p_glGetMaterialfv"}))

    def test_drift_in_anchor_fails_closed(self) -> None:
        drifted = self.original.replace("    wrap_glFlush( params->teb );\n",
                                        "    wrap_glFlush( params->teb, 1 );\n", 1)
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: drifted})

    def test_drift_in_thunk_tail_fails_closed(self) -> None:
        start = self.original.index("static NTSTATUS gl_glFlush")
        end = self.original.index("\n}\n", start)
        broken = self.original[start:end].replace(
            "    return STATUS_SUCCESS;", "    if (params) return STATUS_SUCCESS;", 1)
        drifted = self.original[:start] + broken + self.original[end:]
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: drifted})

    def test_already_patched_is_refused(self) -> None:
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: self.build()})

    def test_missing_debug_channel_anchor_fails_closed(self) -> None:
        drifted = self.original.replace("WINE_DEFAULT_DEBUG_CHANNEL(opengl);", "/* gone */")
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: drifted})

    def test_patch_round_trips_and_touches_one_file(self) -> None:
        patched = self.build()
        diff = gen.render_patch({gen.TARGET_PATH: self.original}, {gen.TARGET_PATH: patched})
        self.assertTrue(diff.startswith("--- a/dlls/opengl32/unix_thunks.c\n"
                                        "+++ b/dlls/opengl32/unix_thunks.c\n"))
        self.assertEqual(diff.count("--- a/"), 1)
        self.assertEqual(_apply_in_memory(self.original, diff), patched)


class RecordFormatTests(unittest.TestCase):
    def test_nine_digits_round_trip_float32(self) -> None:
        values = [0.0, -0.0, 1.0, 0.1, -12345.678, 1e-30, 3.4028235e38, 1.1754944e-38]
        for v in values:
            f = struct.unpack("f", struct.pack("f", v))[0]
            self.assertEqual(struct.pack("f", float("%.9g" % f)), struct.pack("f", f))

    def test_record_fits_wine_debug_buffer(self) -> None:
        # Wine copies each debug line through a 1024-byte buffer, 1023 usable.
        self.assertLess(gen.worst_case_record_length(), 1024, gen.worst_case_record_length())
        self.assertLess(len(gen.sample_record()), 1024)

    def test_format_is_injected_verbatim(self) -> None:
        self.assertIn(gen.c_string_literal(gen.RECORD_FORMAT), gen.render_observer_c())

    def test_wine_trace_ends_its_own_line(self) -> None:
        # Otherwise Wine appends the next API call to this record without
        # its trace prefix, corrupting both independent observations.
        self.assertIn(r'OBSERVER_FORMAT "\n",', gen.render_observer_c())

    def test_parse_record_accepts_sample(self) -> None:
        r = gen.parse_record(gen.sample_record("glFlush", 1))
        self.assertEqual(r["site"], "glFlush")
        self.assertEqual(r["seq"], 1)
        self.assertEqual(r["left"], gen.BUDGET - 1)
        self.assertEqual(len(r["projection"]), 16)
        self.assertEqual(r["depth_func"], 0x0201)

    def test_seq_and_budget_are_consistent(self) -> None:
        # seq counts from 1, left is the fixed budget minus seq.
        for seq in (1, 2, gen.BUDGET):
            r = gen.parse_record(gen.sample_record(seq=seq))
            self.assertEqual(r["seq"], seq)
            self.assertEqual(r["left"], gen.BUDGET - seq)

    def test_parse_record_rejects_geometry(self) -> None:
        with self.assertRaises(ValueError):
            gen.parse_record("WSO seq=1 left=1 vertices=[1 2 3]")

    def test_format_uses_no_truncating_precision(self) -> None:
        self.assertIn("%.9g", gen.RECORD_FORMAT)
        self.assertNotIn("%g", gen.RECORD_FORMAT.replace("%.9g", ""))
        self.assertNotIn("%f", gen.RECORD_FORMAT)

    def test_debug_channel_name_fits_wine_limit(self) -> None:
        self.assertLessEqual(len(gen.DEBUG_CHANNEL), 14, gen.DEBUG_CHANNEL)

    def test_no_environment_budget_override(self) -> None:
        # The budget is fixed; the old env override must be gone.
        self.assertIsInstance(gen.BUDGET, int)
        self.assertEqual(gen.BUDGET, 4096)


class RecordProgramTests(unittest.TestCase):
    """Compiles and runs the generated record program with the host compiler."""

    def _cc(self) -> str:
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("no C compiler available")
        return cc

    def test_record_program_output_matches_python_sample(self) -> None:
        cc = self._cc()
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "rec.c"
            src.write_text(gen.render_record_program(), encoding="utf-8")
            exe = Path(td) / "rec"
            subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                            "-o", str(exe), str(src)], check=True)
            out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
        self.assertEqual(out.rstrip("\n"), gen.sample_record("glFlush", 1))

    def test_record_program_output_parses(self) -> None:
        cc = self._cc()
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "rec.c"
            src.write_text(gen.render_record_program(), encoding="utf-8")
            exe = Path(td) / "rec"
            subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                            "-o", str(exe), str(src)], check=True)
            out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
        record = gen.parse_record(out)
        self.assertEqual(record["site"], "glFlush")
        self.assertEqual(record["depth_func"], 0x0201)


class ReleaseTreeTests(unittest.TestCase):
    """Runs only when WINE110_TREE points at an extracted release tree."""

    def setUp(self) -> None:
        tree = os.environ.get("WINE110_TREE")
        if not tree:
            self.skipTest("set WINE110_TREE to an extracted Wine 11.0 tree")
        self.root = Path(tree)

    def test_sha256_matches_pin(self) -> None:
        data = (self.root / gen.TARGET_PATH).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), gen.PINNED_SHA256)

    def test_emitted_patch_applies_and_reproduces(self) -> None:
        originals = gen.check_source(self.root)
        patched = gen.build_patched_texts(originals)
        diff = gen.render_patch(originals, patched)
        self.assertEqual(diff.count("--- a/"), 1)
        self.assertEqual(gen.verify_patch(diff, self.root), patched)

    def test_patched_tree_compiles(self) -> None:
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("no C compiler available")
        patched = gen.build_patched_texts(gen.check_source(self.root))
        with tempfile.TemporaryDirectory() as td:
            candidate = Path(td) / "unix_thunks.c"
            candidate.write_text(patched[gen.TARGET_PATH], encoding="utf-8")
            flags = [
                "-fsyntax-only", "-std=gnu11", "-D__WINESRC__", "-DWINE_UNIX_LIB",
                "-D_WIN32", "-D_WIN64", "-D__x86_64__",
                # Match the source directory's quoted header lookup before
                # falling back to the generic Wine include tree.
                "-I", str(self.root / "dlls/opengl32"),
                "-I", str(self.root / "include"),
                "-I", str(self.root / "include/wine"),
                "-fms-extensions", "-Wall", "-Wextra", "-Wno-unused-parameter",
                "-Wdeclaration-after-statement", "-Wwrite-strings", "-Wpointer-arith",
            ]
            result = subprocess.run([cc, *flags, str(candidate)],
                                    capture_output=True, text=True)
            diags = [ln for ln in (result.stderr or "").splitlines()
                     if ("error:" in ln or "warning:" in ln)
                     and "unused-command-line" not in ln and "linker' input unused" not in ln]
            self.assertEqual(result.returncode, 0, "\n".join(diags[:20]))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_function(text: str, name: str) -> str:
    header = f"static NTSTATUS {name}( void *args )\n"
    start = text.index(header)
    end = text.index("\n}\n", start)
    return text[start:end]


def _apply_in_memory(original: str, diff: str) -> str:
    """Apply `diff` to text in memory, checking every context line matches."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        target = root / gen.TARGET_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(original, encoding="utf-8")
        patch = root / "p.diff"
        patch.write_text(diff, encoding="utf-8")
        subprocess.run(["patch", "-p1", "-i", str(patch)], cwd=str(root),
                       check=True, capture_output=True)
        return target.read_text(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
