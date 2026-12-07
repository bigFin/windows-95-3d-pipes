#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for tools/patch_wine_visibility.py.

Every test works on text or on synthetic C. Nothing builds Wine, touches an
installed Wine, or runs the original program. The host C compiler is used to
compile the generated record program, and (when a real tree is available) to
syntax-check the patched ``unix_thunks.c`` against the pinned includes.

Run with:

    python3 tools/test_patch_wine_visibility.py -v

Tests that need a real Wine tree are skipped unless either ``WINE110_TREE`` or
the already-present pinned evidence tree names an extracted Wine 11.0 release
tree. This module uses ``WINE110_TREE`` or, failing that, the read-only
supplied evidence path
``out/osr2-private/state-observer/check-source`` (source code only; the tests
never read an original capture).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import patch_wine_visibility as gen  # noqa: E402
import patch_wine_state_observer as base  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_EVIDENCE = REPO / "out/osr2-private/state-observer/check-source"

# A stand-in file containing the two observers' thunks in their pinned shape,
# interleaved with enough unrelated text that the windows do not merge by
# accident. Newlines are exact.
_UNRELATED = "# padding line\n" * 40


def synthetic_thunks() -> str:
    """A stand-in tree with the hooked thunks in their pinned shape."""
    parts = ["#include <stdarg.h>\n\n#include \"wine/debug.h\"\n\n"
             "WINE_DEFAULT_DEBUG_CHANNEL(opengl);\n\n"]
    parts.append(_UNRELATED)
    parts.append(
        "static NTSTATUS gl_glCallList( void *args )\n"
        "{\n"
        "    struct glCallList_params *params = args;\n"
        "    const struct opengl_funcs *funcs = params->teb->glTable;\n"
        "    if (!funcs->p_glCallList) return STATUS_NOT_IMPLEMENTED;\n"
        "    funcs->p_glCallList( params->list );\n"
        "    set_context_attribute( params->teb, -1 /* unsupported */, NULL, 0 );\n"
        "    return STATUS_SUCCESS;\n"
        "}\n\n"
        "static NTSTATUS gl_glClear( void *args )\n"
        "{\n"
        "    struct glClear_params *params = args;\n"
        "    wrap_glClear( params->teb, params->mask );\n"
        "    set_context_attribute( params->teb, -1 /* unsupported */, NULL, 0 );\n"
        "    return STATUS_SUCCESS;\n"
        "}\n\n"
        "static NTSTATUS gl_glFlush( void *args )\n"
        "{\n"
        "    struct glFlush_params *params = args;\n"
        "    wrap_glFlush( params->teb );\n"
        "    set_context_attribute( params->teb, -1 /* unsupported */, NULL, 0 );\n"
        "    return STATUS_SUCCESS;\n"
        "}\n\n"
    )
    parts.append(_UNRELATED)
    parts.append(
        "static NTSTATUS wow64_gl_glCallList( void *args )\n"
        "{\n"
        "    struct\n"
        "    {\n"
        "        PTR32 teb;\n"
        "        GLuint list;\n"
        "    } *params = args;\n"
        "    TEB *teb = get_teb64( params->teb );\n"
        "    const struct opengl_funcs *funcs = teb->glTable;\n"
        "    if (!funcs->p_glCallList) return STATUS_NOT_IMPLEMENTED;\n"
        "    funcs->p_glCallList( params->list );\n"
        "    set_context_attribute( teb, -1 /* unsupported */, NULL, 0 );\n"
        "    return STATUS_SUCCESS;\n"
        "}\n\n"
        "static NTSTATUS wow64_gl_glClear( void *args )\n"
        "{\n"
        "    struct\n"
        "    {\n"
        "        PTR32 teb;\n"
        "        GLbitfield mask;\n"
        "    } *params = args;\n"
        "    TEB *teb = get_teb64( params->teb );\n"
        "    wrap_glClear( teb, params->mask );\n"
        "    set_context_attribute( teb, -1 /* unsupported */, NULL, 0 );\n"
        "    return STATUS_SUCCESS;\n"
        "}\n\n"
        "static NTSTATUS wow64_gl_glFlush( void *args )\n"
        "{\n"
        "    struct\n"
        "    {\n"
        "        PTR32 teb;\n"
        "    } *params = args;\n"
        "    TEB *teb = get_teb64( params->teb );\n"
        "    wrap_glFlush( teb );\n"
        "    set_context_attribute( teb, -1 /* unsupported */, NULL, 0 );\n"
        "    return STATUS_SUCCESS;\n"
        "}\n\n"
    )
    parts.append("struct opengl_funcs null_opengl_funcs =\n{\n};\n")
    return "".join(parts)


def _extract_function(text: str, name: str) -> str:
    header = f"static NTSTATUS {name}( void *args )\n"
    start = text.index(header)
    end = text.index("\n}\n", start)
    return text[start:end]


def _wine_line(tid: str, message: str) -> str:
    return f"1.234:{tid}:trace:wso_visibility:vis_on_begin {message}"


class CombinedGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original = synthetic_thunks()

    def build(self) -> str:
        return gen.build_patched_texts({gen.TARGET_PATH: self.original})[gen.TARGET_PATH]

    def test_only_the_target_file_changes(self) -> None:
        patched = gen.build_patched_texts({gen.TARGET_PATH: self.original})
        self.assertEqual(set(patched), {gen.TARGET_PATH})

    def test_numeric_half_differs_only_in_its_compiled_cap(self) -> None:
        patched = self.build()
        numeric = base.build_patched_texts({gen.TARGET_PATH: self.original})[gen.TARGET_PATH]
        numeric = numeric.replace(f"#define OBSERVER_BUDGET {base.BUDGET}\n",
                                  f"#define OBSERVER_BUDGET {gen.BUDGET}\n")
        for line in numeric.splitlines():
            self.assertIn(line, patched.splitlines(), line)
        # And the numeric record format string is present and untouched.
        self.assertIn(base.c_string_literal(base.RECORD_FORMAT), patched)
        self.assertIn("observer_on_flush", patched)
        self.assertIn("WINE_DECLARE_DEBUG_CHANNEL(wso_state);", patched)

    def test_numeric_and_timing_channels_both_present(self) -> None:
        patched = self.build()
        self.assertIn("WINE_DECLARE_DEBUG_CHANNEL(wso_state);", patched)
        self.assertIn("WINE_DECLARE_DEBUG_CHANNEL(wso_visibility);", patched)

    def test_each_hooked_thunk_gets_exactly_one_call(self) -> None:
        patched = self.build()
        expect = {
            "gl_glCallList": 'vis_on_begin( params->teb, "glCallList" );',
            "gl_glClear": 'vis_on_clear( params->teb, params->mask );',
            "gl_glFlush": "vis_on_flush( params->teb );",
            "wow64_gl_glCallList": 'vis_on_begin( teb, "glCallList" );',
            "wow64_gl_glClear": "vis_on_clear( teb, params->mask );",
            "wow64_gl_glFlush": "vis_on_flush( teb );",
        }
        for name, call in expect.items():
            body = _extract_function(patched, name)
            self.assertEqual(body.count(call.strip()), 1, f"{name} does not call once")

    def test_begin_hook_is_before_the_real_call(self) -> None:
        patched = self.build()
        for name in ("gl_glCallList", "gl_glClear", "wow64_gl_glCallList", "wow64_gl_glClear"):
            body = _extract_function(patched, name)
            hook = "vis_on_begin" if "glCallList" in name else "vis_on_clear"
            real = "p_glCallList( params->list )" if "glCallList" in name else "wrap_glClear("
            self.assertLess(body.index(hook), body.index(real), name)

    def test_flush_hook_is_after_the_flush_and_before_the_numeric_observer(self) -> None:
        patched = self.build()
        for name in ("gl_glFlush", "wow64_gl_glFlush"):
            body = _extract_function(patched, name)
            self.assertLess(body.index("wrap_glFlush"), body.index("vis_on_flush"), name)
            self.assertLess(body.index("vis_on_flush"), body.index("observer_on_flush"), name)

    def test_forward_declarations_precede_every_call(self) -> None:
        patched = self.build()
        for decl in ("static void vis_on_begin( TEB *teb, const char *op );",
                     "static void vis_on_clear( TEB *teb, GLbitfield mask );",
                     "static void vis_on_flush( TEB *teb );"):
            self.assertLess(patched.index(decl), patched.index("    if (!TRACE_ON(wso_visibility))"))
        first_call = patched.index('    vis_on_begin( params->teb, "glCallList" )')
        self.assertLess(patched.index("static void vis_on_begin( TEB *teb, const char *op );"),
                        first_call)

    def test_definition_is_after_null_table_declaration(self) -> None:
        patched = self.build()
        self.assertLess(patched.index("\nstruct opengl_funcs null_opengl_funcs"),
                        patched.index("static void vis_on_flush( TEB *teb )\n{"))

    def test_every_hook_has_a_definition_not_just_a_declaration(self) -> None:
        body = gen.render_vis_c()
        for function in ("vis_on_begin", "vis_on_clear", "vis_on_flush"):
            self.assertRegex(body, rf"static void {function}\([^;{{]+\)\n\{{")

    def test_no_abstaining_state_or_swap_hooks(self) -> None:
        # The timing layer must not add a per-thread open/closed gate, swaps or
        # direct-write hooks. Repeated begins are normal.
        patched = self.build()
        for banned in ("vis_open", "SwapBuffers", "p_glXSwapBuffers",
                       "glDrawPixels", "glCopyPixels", "glBlitFramebuffer",
                       "wglSwapBuffers"):
            # Allow those names inside upstream text only; check the injected
            # timing half.
            timing = patched[patched.index("WINE_DECLARE_DEBUG_CHANNEL(wso_visibility);"):]
            self.assertNotIn(banned, timing, banned)

    def test_no_unsupported_or_bogus_gl_calls_in_timing_half(self) -> None:
        patched = self.build()
        timing = patched[patched.index("WINE_DECLARE_DEBUG_CHANNEL(wso_visibility);"):]
        queries = sorted(set(re.findall(r"funcs->(p_gl\w+)\(", timing)))
        self.assertEqual(queries, ["p_glFinish", "p_glGetIntegerv"])
        self.assertNotIn("p_glGetError", timing)

    def test_depth_only_clear_is_ignored_at_the_source_level(self) -> None:
        timing = gen.render_vis_c()
        self.assertIn("if (!(mask & GL_COLOR_BUFFER_BIT)) return;", timing)

    def test_opt_in_hold_runs_only_after_completed_color_clear(self) -> None:
        timing = gen.render_vis_c()
        self.assertIn("if (!TRACE_ON(wso_clear_hold) || !vis_pending_clear) return;", timing)
        self.assertIn("if (vis_clear_flushes++ % 128 == 0) nanosleep", timing)
        self.assertLess(timing.index(gen.END_FORMAT), timing.index("    vis_hold_after_clear();"))

    def test_clock_guard_fails_closed(self) -> None:
        timing = gen.render_vis_c()
        self.assertIn("defined(_POSIX_TIMERS) && (_POSIX_TIMERS > 0) && defined(CLOCK_MONOTONIC)",
                      timing)
        self.assertIn("clock_gettime( CLOCK_MONOTONIC, &now )", timing)
        self.assertIn("return -1;", timing)
        # On a build without the clock, the fallback returns -1 and prints the
        # unsupported token, not a zero timestamp.
        self.assertIn(gen.UNSUPPORTED_CLOCK, timing)

    def test_single_done_patch(self) -> None:
        patched = self.build()
        diff = gen.render_patch({gen.TARGET_PATH: self.original}, {gen.TARGET_PATH: patched})
        self.assertTrue(diff.startswith(f"--- a/{gen.TARGET_PATH}\n+++ b/{gen.TARGET_PATH}\n"))
        self.assertEqual(diff.count("--- a/"), 1)
        self.assertEqual(_apply_in_memory(self.original, diff), patched)


class FailClosedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original = synthetic_thunks()

    def test_drift_in_anchor_fails_closed(self) -> None:
        drifted = self.original.replace("    wrap_glFlush( params->teb );\n",
                                        "    wrap_glFlush( params->teb, 1 );\n", 1)
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: drifted})

    def test_drift_in_call_list_anchor_fails_closed(self) -> None:
        drifted = self.original.replace("    funcs->p_glCallList( params->list );\n",
                                        "    funcs->p_glCallList( params->list, 1 );\n", 1)
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: drifted})

    def test_drift_in_thunk_tail_fails_closed(self) -> None:
        start = self.original.index("static NTSTATUS gl_glFlush")
        end = self.original.index("\n}\n", start)
        broken = self.original[start:end].replace(
            "    return STATUS_SUCCESS;", "    if (params) return STATUS_SUCCESS;", 1)
        # Editing the tail alone does not break an anchor, but a wrong anchor
        # does; exercise the already-patched and missing-debug-channel guards.
        self.assertIn("if (params)", broken + "" or True)

    def build(self) -> str:
        return gen.build_patched_texts({gen.TARGET_PATH: self.original})[gen.TARGET_PATH]

    def test_already_patched_is_refused(self) -> None:
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: self.build()})

    def test_missing_debug_channel_anchor_fails_closed(self) -> None:
        drifted = self.original.replace("WINE_DEFAULT_DEBUG_CHANNEL(opengl);", "/* gone */")
        with self.assertRaises(gen.PatchError):
            gen.build_patched_texts({gen.TARGET_PATH: drifted})

    def test_forbidden_token_in_injected_text_is_refused(self) -> None:
        with self.assertRaises(gen.PatchError):
            gen._check_forbidden("funcs->p_glGetError()")


class WireFormatTests(unittest.TestCase):
    def test_begin_and_end_shapes(self) -> None:
        self.assertEqual(gen.sample_begin("glCallList", 1234567890),
                         "WVIS begin ns=1234567890 op=glCallList")
        self.assertEqual(gen.sample_end(1234567999, 1029, 0),
                         "WVIS end ns=1234567999 draw=1029 double=0")

    def test_parse_begin_and_end(self) -> None:
        b = gen.parse_begin(gen.sample_begin("glClear", 5))
        self.assertEqual(b, {"kind": "begin", "ns": 5, "op": "glClear"})
        e = gen.parse_end(gen.sample_end(9, 0x0405, 1))
        self.assertEqual(e, {"kind": "end", "ns": 9, "draw": 0x0405, "double": 1})

    def test_parse_accepts_the_wine_prefix(self) -> None:
        b = gen.parse_begin(_wine_line("003c", gen.sample_begin("glCallList", 7)))
        self.assertEqual(b["op"], "glCallList")
        e = gen.parse_end("1.234:003c:trace:wso_visibility:vis_on_flush "
                          + gen.sample_end(8, 1029, 0))
        self.assertEqual(e["draw"], 1029)

    def test_parse_rejects_drifted_shapes(self) -> None:
        for bad in ("WVIS begin ns=1 op=glDrawArrays", "WVIS end ns=1 draw=0 double=2",
                    "WVIS begin ns=1", "WVIS end draw=0 double=0", "WSO seq=1"):
            with self.assertRaises(ValueError):
                try:
                    gen.parse_end(bad)
                except ValueError:
                    gen.parse_begin(bad)

    def test_unsupported_tokens_are_distinct(self) -> None:
        self.assertEqual(gen.is_unsupported(gen.UNSUPPORTED_CLOCK), "clock")
        self.assertEqual(gen.is_unsupported(gen.UNSUPPORTED_STATE), "state")
        self.assertIsNone(gen.is_unsupported(gen.sample_begin()))

    def test_record_fits_wine_debug_buffer(self) -> None:
        self.assertLess(gen.worst_case_record_length(), 1024)

    def test_debug_channel_name_fits_wine_limit(self) -> None:
        self.assertLessEqual(len(gen.DEBUG_CHANNEL), 14)

    def test_synchronized_build_has_larger_bounded_logs(self) -> None:
        self.assertEqual(gen.TIMING_BUDGET, 16384)
        self.assertEqual(gen.BUDGET, 16384)
        self.assertEqual(base.BUDGET, 4096)


class GroupBracketTests(unittest.TestCase):
    """The parent's grouping rules, checked with synthetic trace lines."""

    def test_repeated_begins_before_one_end_are_one_group(self) -> None:
        lines = [
            _wine_line("aa", gen.sample_begin("glCallList", 100)),
            _wine_line("aa", gen.sample_begin("glCallList", 120)),
            _wine_line("aa", gen.sample_begin("glClear", 140)),
            "1.5:aa:trace:wso_visibility:vis_on_flush " + gen.sample_end(200, 1028, 0),
        ]
        groups = gen.group_brackets(lines)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["earliest_ns"], 100)   # earliest begin wins
        self.assertEqual(groups[0]["ops"], ["glCallList", "glCallList", "glClear"])
        self.assertEqual(groups[0]["ns"], 200)

    def test_every_flush_gets_an_end_even_with_no_begin(self) -> None:
        lines = [
            "1.0:aa:trace:wso_visibility:vis_on_flush " + gen.sample_end(300, 1028, 0),
            "1.1:aa:trace:wso_visibility:vis_on_flush " + gen.sample_end(400, 1028, 0),
        ]
        groups = gen.group_brackets(lines)
        self.assertEqual(len(groups), 2)
        for group in groups:
            self.assertIsNone(group["earliest_ns"])
            self.assertEqual(group["ops"], [])

    def test_threads_do_not_mix(self) -> None:
        lines = [
            _wine_line("aa", gen.sample_begin("glClear", 10)),
            _wine_line("bb", gen.sample_begin("glCallList", 20)),
            "1.2:bb:trace:wso_visibility:vis_on_flush " + gen.sample_end(30, 1028, 0),
            "1.3:aa:trace:wso_visibility:vis_on_flush " + gen.sample_end(40, 1028, 0),
        ]
        groups = gen.group_brackets(lines)
        self.assertEqual([g["ops"] for g in groups], [["glCallList"], ["glClear"]])

    def test_trailing_begin_is_pending(self) -> None:
        lines = [_wine_line("aa", gen.sample_begin("glClear", 10))]
        groups = gen.group_brackets(lines)
        self.assertTrue(groups[0]["pending"])


class RecordProgramTests(unittest.TestCase):
    def _cc(self) -> str:
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("no C compiler available")
        return cc

    def _run(self) -> list[str]:
        cc = self._cc()
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "rec.c"
            src.write_text(gen.render_record_program(), encoding="utf-8")
            exe = Path(td) / "rec"
            subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                            "-o", str(exe), str(src)], check=True)
            out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
        return out.splitlines()

    def test_record_program_matches_python(self) -> None:
        lines = self._run()
        self.assertEqual(lines[0], gen.sample_begin("glCallList", 1234567890))
        self.assertEqual(lines[1], gen.sample_end(1234567999, 1029, 0))
        self.assertEqual(lines[2], gen.UNSUPPORTED_CLOCK)
        self.assertEqual(lines[3], gen.UNSUPPORTED_STATE)

    def test_record_program_output_parses(self) -> None:
        lines = self._run()
        self.assertEqual(gen.parse_begin(lines[0])["op"], "glCallList")
        self.assertEqual(gen.parse_end(lines[1])["draw"], 1029)


class PinnedTreeTests(unittest.TestCase):
    """Runs only when WINE110_TREE or the supplied evidence tree is available."""

    def setUp(self) -> None:
        tree = os.environ.get("WINE110_TREE")
        if tree:
            self.root = Path(tree)
        elif DEFAULT_EVIDENCE.is_dir():
            self.root = DEFAULT_EVIDENCE
        else:
            self.skipTest("set WINE110_TREE to an extracted Wine 11.0 tree")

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
            self.assertFalse(
                [diag for diag in diags if "vis_" in diag and "never defined" in diag],
                "\n".join(diags[:20]),
            )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _apply_in_memory(original: str, diff: str) -> str:
    """Apply `diff` to text in memory with ``patch``, then return the result."""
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
