from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "overlays/tooling"))
from patch_blackjack_boot import transform


SOURCE = '''mod benchmark;
mod boot_palette;
mod power;
fn main() {
    boot_stage("HAL initialized");
    let bus = board_i2c_with_timeout();
    let mut power = power::Power::new(bus);
    let (ptr, len) = init_board_psram();
    assert!(len >= snap_offset + WIDTH * HEIGHT * 2);
    let (boot_seed, (felt, back)) = boot_entropy(p.RNG, p.ADC1);
    let (app, benchmark_workspace, snapshot) = build_app(ptr, boot_seed, felt, back);
    boot_stage("App initialized in PSRAM");
    boot_stage("ST7789 initialized");
    boot_stage("audio DMA initialized");
    power.refresh();
        app.tick(now);
}
'''


class BlackjackBootOverlayTests(unittest.TestCase):
    def test_keeps_released_board_setup_and_boot_entropy(self):
        source = SOURCE.replace("board_i2c_with_timeout", "board_i2c_with_updated_timeout")
        result = transform(source)
        for statement in ("board_i2c_with_updated_timeout", "power::Power::new(bus)", "mod boot_palette;",
                          "init_board_psram()", "boot_entropy(p.RNG, p.ADC1)", "power.refresh()"):
            self.assertEqual(result.count(statement), source.count(statement), statement)
        flow = ["init_board_psram()", "ST7789 initialized", "initialize_packed_banks(banks)",
                "build_app(ptr", "arm_dual_launcher(p.FLASH)", "loading 100: ready"]
        self.assertEqual([result.index(stage) for stage in flow], sorted(result.index(stage) for stage in flow))

    def test_rejects_unrecognized_initialization_and_ambiguous_anchors(self):
        for source in (SOURCE.replace("App initialized in PSRAM", "Different app initialization"),
                       SOURCE + '    boot_stage("audio DMA initialized");\n'):
            with self.assertRaises(ValueError):
                transform(source)

    def test_preferences_bridge_is_exclusive_to_supported_dual_build(self):
        self.assertNotIn("boot_preference::", transform(SOURCE))
        result = transform(SOURCE, True)
        for hook in ("boot_preference::selection(&mut dual_flash)", "app.set_dual_boot_preference(boot_preference)",
                     "app.take_dual_boot_request()", "boot_preference::save_selection(&mut dual_flash, mode)",
                     "app.finish_dual_boot_request(saved)"):
            self.assertEqual(result.count(hook), 1)


if __name__ == "__main__":
    unittest.main()
