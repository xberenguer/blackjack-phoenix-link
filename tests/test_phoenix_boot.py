import hashlib
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "overlays/phoenix/coin-cache"
SPEC = importlib.util.spec_from_file_location("bundle_builder", ROOT / "tools/build-components.py")
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)

BOOT_SOURCE = '''#include "dual_launcher.h"
void queueUsb(const String& line) {
  if (usbOutput.length() + line.length() + 1 > 4096) { ++usbQueueDrops; return; }
}
void reportStatus() {
  String line = "status";
}
void setup() {
  const auto blackjackTheme = rollBlackjackTheme();
  M5.begin(config);
  launchGame(blackjackTheme);
  const bool fresh125=uiInitFresh(outcomeRandom125);
  audioInit(false);
  uiLoading(2);
  uiPrepareEffects();
  uiLoading(3);
  uiFrame();
  reportStatus();
}
'''

UI_SOURCE = '''
bool uiInitFresh() {
#ifndef UI_HOST_TEST
  audioRegisterReferenceCues();
#endif
}
bool uiPrepareEffects(){preparePickupSamples();const bool ready=prepareEffectFrames();const bool titleReady=major_material153::init();if(!coin_sampler::info().ready){const uint32_t begin=micros();coin_sampler::prepare();coinMapsBuildUs=micros()-begin;}return ready&&titleReady;}
void uiLoading(uint8_t prepared){
 if(!initialized)return;
 rasterScene(millis());
 fill(87,72,66*std::min<unsigned>(prepared,3)/3,4,0xff6e);
}
'''


class PhoenixBootTests(unittest.TestCase):
    def test_reference_pcm_is_joined_before_registration_and_first_playable_frame(self):
        result = BUILDER.patch_phoenix_start(BOOT_SOURCE)
        steps = ("showPhoenixLoading()", "preparePrimary()", "uiInitFresh(outcomeRandom125)", "audioInit(false)",
                 "uiPrepareEffects()", "finishPreparation()", "audioRegisterReferenceCues()", "uiLoading(3)", "uiFrame()")
        positions = [result.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("line.length() + 1 > 8192", result)

    def test_only_a_qualified_saved_phoenix_mode_starts_the_worker_before_display(self):
        result = BUILDER.patch_phoenix_start(BOOT_SOURCE)
        gate = ("#if defined(DUAL_BOOT_PREFERENCES)\n"
                "  if (boot_preference::selection() == boot_preference::Mode::Phoenix)\n"
                "    dual_assets::startAudioPreparation();\n#endif\n")
        self.assertEqual(result.count("startAudioPreparation();"), 1)
        self.assertIn(gate, result)
        self.assertLess(result.index("rollBlackjackTheme()"), result.index(gate))
        self.assertLess(result.index(gate), result.index("M5.begin(config)"))

    def test_classic_psram_flag_is_removed_only_from_the_pinned_s3_dual_build(self):
        option = "    -mfix-esp32-psram-cache-issue\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            ini = path / "platformio.ini"
            for board in ("esp32-s3-devkitc-1", "esp32dev"):
                ini.write_text(f"platform = espressif32@6.12.0\nboard = {board}\nextra_scripts =\n"
                               f"    post:scripts/merge_firmware.py\nbuild_flags =\n{option}")
                BUILDER.configure_phoenix(path, dual=False)
                self.assertIn(option, ini.read_text())
                BUILDER.configure_phoenix(path, dual=True)
                self.assertEqual(option in ini.read_text(), board == "esp32dev")

    def test_boot_progress_only_repaints_the_qualified_fill_rectangle(self):
        result = BUILDER.patch_phoenix_ui_start(UI_SOURCE)
        self.assertNotIn("audioRegisterReferenceCues();", result)
        self.assertLess(result.index("if(prepared>1)"), result.index("rasterScene(millis())"))
        self.assertIn("M5.Display.fillRect(87,72,66*std::min<unsigned>(prepared,3)/3,4,0xff6e)", result)
        with self.assertRaisesRegex(ValueError, "loading frame layout"):
            BUILDER.patch_phoenix_ui_start(UI_SOURCE.replace("fill(87,72,66", "fill(85,72,66"))

    def test_sparse_coin_cache_expands_to_the_exact_target_golden_and_rejects_corruption(self):
        encoded = (CACHE / "coin_cache_data.inc").read_text()
        payload = re.search(r"packedCoinCache\[\] = \{(.*?)\};", encoded, re.S)[1]
        geometry = zlib.decompress(bytes(int(value, 16) for value in re.findall(r"0x[0-9a-f]{2}", payload)))
        self.assertEqual(len(geometry), 85888)
        compiler = shutil.which("c++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "clean_coins.h").write_text("namespace clean_coins { constexpr unsigned frameCount = 16; }\n")
            (path / "coin_sampler.h").write_text('''#include <cstdint>
namespace coin_sampler {
constexpr unsigned minSize=16,maxSize=30,rollCount=32;
constexpr uint32_t validBit=1u<<31;
constexpr int canonicalRows=50;
struct Row {uint16_t offset;int8_t left,right;};
struct Span {int8_t left,right;};
struct Map {uint32_t base;uint16_t row;uint8_t reach,reserved;};
}
''')
            source = path / "cache.cpp"
            source.write_text('''#include "coin_cache_expand.h"
#include <cassert>
#include <cstdio>
int main() {
    using namespace coin_sampler::packed_cache;
    alignas(4) static uint8_t cache[cacheBytes];
    static uint8_t original[packedCoinDecodedBytes];
    assert(std::fread(original,1,sizeof(original),stdin)==sizeof(original));
    const auto restore = [&] { std::memcpy(inflateDestination(cache),original,sizeof(original)); };
    restore();
    assert(expand(cache));
    assert(std::fwrite(cache,1,sizeof(cache),stdout)==sizeof(cache));
    restore();
    constexpr uint8_t badCorrection[] = {0, 1};
    assert(!expand(cache, [](Stage) {}, badCorrection, sizeof(badCorrection)));
    restore();
    inflateDestination(cache)[packedCoinDecodedBytes - 1] ^= 255;
    assert(!expand(cache));
}
''')
            target = path / "cache"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", path,
                            "-I", CACHE, source, "-o", target], check=True)
            result = subprocess.run([target], input=geometry, capture_output=True, check=True)
            self.assertEqual(len(result.stdout), 847104)
            self.assertEqual(hashlib.sha256(result.stdout).hexdigest(),
                             "b5b01d823016847cbbdd8bcaa61a3e179cd4e9d705c59a9f274225edcb66970b")


if __name__ == "__main__":
    unittest.main()
