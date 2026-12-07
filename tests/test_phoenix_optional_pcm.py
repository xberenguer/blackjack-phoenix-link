"""Exercise the real pack() guard without an ELF/compiler/ffmpeg dependency."""
import ast
from pathlib import Path
import re
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
PACKER = ROOT / 'overlays/tooling/pack_phoenix.py'
LEGACY = frozenset({'k_hold_start', 'k_feature_end', 'k_big_win', 'k_free_end', 'k_coin_rain'})


def pack_namespace(original, symbols, contents=b'0123456789abcdef'):
    # Compile only the real function and literal guard definition, without
    # executing the packer's CLI, reading an ELF or encoding any actual audio.
    tree = ast.parse(PACKER.read_text())
    nodes = [node for node in tree.body if (
        isinstance(node, ast.FunctionDef) and node.name == 'pack'
        or isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == 'OPTIONAL_LEGACY_PCM'
            for target in node.targets))]
    assert len(nodes) == 2
    def checked_codec(command, **kwargs):
        if '-c:a' in command:
            assert kwargs['input'] == contents
            return b'FLAC'
        assert kwargs['input'] == b'FLAC'
        return contents
    codec = Mock(side_effect=checked_codec)
    namespace = dict(re=re, original=original, symbols=symbols, sources={}, assets=[],
                     subprocess=SimpleNamespace(check_output=codec))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(PACKER), 'exec'), namespace)
    assert namespace['OPTIONAL_LEGACY_PCM'] == LEGACY
    return namespace, codec


class OptionalLegacyPCMTests(unittest.TestCase):
    def test_absent_from_both_source_and_ELF_skips_only_known_removed_banks(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / 'audio_cues.cpp').write_text('// Actual current source has no legacy declarations.\n')
            for name in LEGACY:
                with self.subTest(name=name):
                    ns, codec = pack_namespace(source, {})
                    ns['pack']('audio_cues.cpp', name, '(anonymous namespace)::', 'int16_t', 2)
                    self.assertEqual(ns['assets'], [])
                    self.assertEqual(ns['sources']['audio_cues.cpp'], (source / 'audio_cues.cpp').read_text())
                    codec.assert_not_called()

    def test_both_present_still_encodes_verifies_and_replaces_legacy_declaration(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            for name in LEGACY:
                with self.subTest(name=name):
                    (source / 'audio_cues.cpp').write_text(f'alignas(4) const int16_t {name}[]={{\n  1,2,3,4,5,6,7,8\n}};\n')
                    ns, codec = pack_namespace(source, {'(anonymous namespace)::' + name: b'0123456789abcdef'})
                    ns['pack']('audio_cues.cpp', name, '(anonymous namespace)::', 'int16_t', 2)
                    self.assertEqual(len(ns['assets']), 1)
                    self.assertEqual(ns['assets'][0][2:], (16, True))
                    self.assertIn(f'const int16_t (&{name})[8] = dual_assets::array<int16_t, 8>(0);', ns['sources']['audio_cues.cpp'])
                    self.assertEqual(codec.call_count, 2)

    def test_source_declaration_without_matching_ELF_symbol_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            for name in LEGACY:
                with self.subTest(name=name):
                    (source / 'audio_cues.cpp').write_text(f'const int16_t {name}[]={{\n  1,2\n}};\n')
                    ns, codec = pack_namespace(source, {})
                    with self.assertRaisesRegex(AssertionError, 'source/ELF mismatch'):
                        ns['pack']('audio_cues.cpp', name, '(anonymous namespace)::', 'int16_t', 2)
                    codec.assert_not_called()

    def test_ELF_symbol_without_matching_source_declaration_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / 'audio_cues.cpp').write_text('// No declaration.\n')
            for name in LEGACY:
                with self.subTest(name=name):
                    ns, codec = pack_namespace(source, {'(anonymous namespace)::' + name: b'0123456789abcdef'})
                    with self.assertRaisesRegex(AssertionError, 'source/ELF mismatch'):
                        ns['pack']('audio_cues.cpp', name, '(anonymous namespace)::', 'int16_t', 2)
                    codec.assert_not_called()

    def test_unknown_or_required_missing_cues_are_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / 'audio_cues.cpp').write_text('// Missing required declarations.\n')
            for name in ('k_count_up', 'k_new_required_cue'):
                with self.subTest(name=name):
                    ns, codec = pack_namespace(source, {})
                    with self.assertRaises(KeyError):
                        ns['pack']('audio_cues.cpp', name, '(anonymous namespace)::', 'int16_t', 2)
                    codec.assert_not_called()

    def test_legacy_name_in_another_file_does_not_get_optional_treatment(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / 'other.cpp').write_text('// No declaration.\n')
            ns, codec = pack_namespace(source, {})
            with self.assertRaises(KeyError):
                ns['pack']('other.cpp', 'k_hold_start', '(anonymous namespace)::', 'int16_t', 2)
            codec.assert_not_called()


if __name__ == '__main__':
    unittest.main()
