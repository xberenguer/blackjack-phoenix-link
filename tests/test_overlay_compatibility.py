"""Source-only overlay compatibility; no compilers, downloads or device access."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('compatibility_builder', ROOT / 'tools/build-components.py')
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


def pointer_hunk():
    rows = (ROOT / 'overlays/phoenix/runtime.patch').read_text().splitlines(keepends=True)
    header = ''
    for i, row in enumerate(rows):
        if row.startswith('--- a/'):
            header = row + rows[i + 1]
        if row.startswith('@@ '):
            end = i + 1
            while end < len(rows) and not rows[end].startswith(('@@ ', '--- a/')):
                end += 1
            hunk = ''.join(rows[i:end])
            if '-uint8_t* compressed=nullptr;uint32_t fileBytes=0;\n' in hunk:
                return header + hunk
    raise AssertionError('Required exact music mapping hunk missing')


class OverlayCompatibilityTests(unittest.TestCase):
    def transform_pointer(self, source):
        with tempfile.TemporaryDirectory(prefix='dual-overlay-context-') as temporary:
            root = Path(temporary)
            (root / 'overlays/phoenix').mkdir(parents=True)
            (root / 'overlays/phoenix/runtime.patch').write_text(pointer_hunk())
            (root / 'input/src').mkdir(parents=True)
            (root / 'input/src/audio_music.cpp').write_text(source)
            original = BUILDER.OVERLAYS
            try:
                BUILDER.OVERLAYS = root / 'overlays'
                return BUILDER.contextual_results('phoenix', root / 'input', {'src/audio_music.cpp': {}})['src/audio_music.cpp'].decode()
            finally:
                BUILDER.OVERLAYS = original

    def test_music_mapping_accepts_old_and_new_counter_catalogues_without_changing_them(self):
        stable = ('uint8_t* compressed=nullptr;uint32_t fileBytes=0;\n'
                  'bool holdIndexMatches=false;\n'
                  'int16_t* completionBlock=nullptr;uint32_t completionFNV=0;\n'
                  'int16_t* awardBlock=nullptr;uint32_t awardFNV=0;\n')
        for diagnostic in ('', 'std::atomic<uint32_t> abandonedFiniteTails{0};\n'):
            counters = ('std::atomic<uint32_t> queuedFrames{0},loops{0},retries{0},underruns{0};\n'
                        'std::atomic<uint32_t> maxPumpUs{0},maxWrapUs{0};\n'
                        + diagnostic + 'std::atomic<uint32_t> rangeBegin{0},rangeEnd{0};\n')
            with self.subTest(new_output_recovery=bool(diagnostic)):
                result = self.transform_pointer(counters + stable)
                self.assertTrue(result.startswith(counters))
                self.assertEqual(result.count('const uint8_t* compressed=nullptr;uint32_t fileBytes=0;'), 1)
                self.assertEqual(result.count('void releaseMusicMapping(){'), 1)
                self.assertIn('spi_flash_munmap(musicMapping);', result)
                self.assertTrue(result.endswith(stable.split('\n', 1)[1]))

    def test_music_mapping_still_rejects_drift_and_ambiguous_preimages(self):
        stable = ('uint8_t* compressed=nullptr;uint32_t fileBytes=0;\n'
                  'bool holdIndexMatches=false;\n'
                  'int16_t* completionBlock=nullptr;uint32_t completionFNV=0;\n'
                  'int16_t* awardBlock=nullptr;uint32_t awardFNV=0;\n')
        for text in (stable.replace('uint8_t* compressed', 'uint8_t *compressed'), stable + stable):
            with self.assertRaisesRegex(ValueError, 'expected one exact hunk'):
                self.transform_pointer(text)

    def test_overlay_preserves_the_upstream_hidden_only_color_catalogues(self):
        guards = json.loads((ROOT / 'overlays/guards.json').read_text())['components']['blackjack']
        patch = (ROOT / 'overlays/blackjack/runtime.patch').read_text()
        self.assertNotIn('src/canvas.rs', guards)
        self.assertNotIn('src/render.rs', guards)
        self.assertNotIn('BACKGROUND_NAMES', patch)
        self.assertNotIn('CARD_BACK_NAMES', patch)
        # Theme handoff still supports the mystery and diagnostic colours;
        # retaining four normal names does not remove their rendering support.
        handoff = (ROOT / 'overlays/blackjack/add/firmware/src/theme_handoff.rs').read_text()
        self.assertIn('(felt == 4 && back == 4)', handoff)
        self.assertIn('(felt == 2 && back == 4)', handoff)

    def test_automatic_workflow_requests_one_compiler_job(self):
        workflow = (ROOT / '.github/workflows/rebuild.yml').read_text()
        self.assertIn('--output "$RUNNER_TEMP/components" --jobs 1', workflow)


if __name__ == '__main__':
    unittest.main()
