from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "overlays/tooling"))
from patch_blackjack_boot import (
    overlap_panel_startup, schedule_rom_preload, transform, transform_packed_banks,
    transform_panel, transform_usb,
)


SOURCE = '''mod benchmark;
mod boot_palette;
mod power;
fn boot_stage(stage: &str) {
    esp_println::println!("STARDUST BOOT {stage}");
}
fn main() {
    boot_stage("HAL initialized");
    let bus = board_i2c_with_timeout();
    let mut power = power::Power::new(bus);
    boot_stage("PSRAM initialization");
    let (ptr, len) = memory.raw_parts();
    let (ptr, len) = init_board_psram();
    assert!(len >= snap_offset + WIDTH * HEIGHT * 2);
    let (boot_seed, (felt, back)) = boot_entropy(p.RNG, p.ADC1);
    let (app, benchmark_workspace, snapshot) = build_app(ptr, boot_seed, felt, back);
    boot_stage("App initialized in PSRAM");
    boot_stage("ST7789 initialized");
    boot_stage("audio DMA initialized");
    let mut debug = usb::Debug::new(UsbSerialJtag::new(p.USB_DEVICE));
    power.refresh();
        app.tick(now);
            debug.push_us = us() - t;
}
'''


class BlackjackBootOverlayTests(unittest.TestCase):
    def test_decoded_banks_cannot_overlap_high_simulation_and_host_gets_full_low_bound(self):
        capacity = "    assert!(len >= snap_offset + WIDTH * HEIGHT * 2);\n"
        reservation = "    let _simulation = unsafe { simulation_host::Host::reserve(ptr, len, snap_offset + WIDTH * HEIGHT * 2) };\n"
        result = transform(SOURCE.replace(capacity, capacity + reservation))
        begin = result.index("    let banks_offset =")
        end = result.index("\n", result.index("    let _simulation =", begin))
        actual_boot_reservation = result[begin:end]
        harness = r'''
use std::sync::atomic::{AtomicUsize, Ordering};
static CALLS: AtomicUsize = AtomicUsize::new(0);
static LOW_END: AtomicUsize = AtomicUsize::new(0);
mod stardust_blackjack { pub mod assets { pub const PACKED_BANK_BYTES: usize = 2_374_384; } }
mod simulation_host {
    pub struct Host;
    impl Host {
        pub unsafe fn reserve(_: *mut u8, _: usize, low_end: usize) -> Self {
            super::CALLS.fetch_add(1, super::Ordering::SeqCst);
            super::LOW_END.store(low_end, super::Ordering::SeqCst);
            Self
        }
    }
}
#[allow(non_snake_case)]
fn boot(app_bytes: usize) {
    let WIDTH = 240;
    let HEIGHT = 135;
    let len = 0x800000;
    let stride = (app_bytes + 63) & !63;
    let snap_offset = stride * 2;
    let ptr = std::ptr::null_mut();
    BOOT_RESERVATION
}
fn main() {
    std::panic::set_hook(Box::new(|_| {}));
    boot(218_688);
    assert_eq!(CALLS.load(Ordering::SeqCst), 1);
    assert_eq!(LOW_END.load(Ordering::SeqCst), 2_876_592);
    CALLS.store(0, Ordering::SeqCst);
    // This fits in total8MiB but intrudes into the separately owned high2MiB.
    assert!(std::panic::catch_unwind(|| boot(2_100_000)).is_err());
    assert_eq!(CALLS.load(Ordering::SeqCst), 0, "must reject overlap before reserving simulation ownership");
}
'''.replace("BOOT_RESERVATION", actual_boot_reservation)
        rustc = shutil.which("rustc") or str(Path.home() / ".cargo/bin/rustc")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "psram.rs"
            target = Path(directory) / "psram"
            source.write_text(harness)
            subprocess.run([rustc, "--edition=2021", "-Dwarnings", source, "-o", target], check=True)
            subprocess.run([target], check=True)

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
        for hook in ("boot_preference::resolve_start(&mut dual_flash, launch_theme.is_some())",
                     "esp_hal::system::software_reset()", "app.set_dual_boot_preference(boot_preference)",
                     "app.take_dual_boot_request()", "boot_preference::save_selection(&mut dual_flash, mode)",
                     "app.finish_dual_boot_request(saved)"):
            self.assertEqual(result.count(hook), 1)
        self.assertLess(result.index("boot_preference::resolve_start"), result.index("init_board_psram()"))
        self.assertLess(result.index("loading 100: ready"), result.index("boot_preference::confirm_start"))

    def test_panel_removes_only_redundant_command_and_never_required_waits(self):
        panel = """        reset.set_low();
        d.delay_millis(10);
        reset.set_high();
        d.delay_millis(120);
        s.cmd(0x01, &[]);
        d.delay_millis(150);
        s.cmd(0x11, &[]);
        d.delay_millis(120);
        s.cmd(0x29, &[]);
        d.delay_millis(20);
"""
        amended = transform_panel(panel)
        self.assertEqual(amended, panel.replace("        s.cmd(0x01, &[]);\n        d.delay_millis(150);\n", ""))
        self.assertEqual(transform_panel(amended), amended)
        with self.assertRaisesRegex(ValueError, "unexpected hardware panel reset"):
            transform_panel(panel.replace("120", "10"))

    def test_usb_status_exposes_three_startup_timestamps(self):
        source = '''    pub push_us: u64,
            push_us: 0,
            "menu_key={}",
            menu_key
                b'b' => Some(Event::Tap(Key::Blue)),
'''
        result = transform_usb(source)
        for name in ("boot_first_us", "boot_assets_us", "boot_ready_us"):
            self.assertIn(f"pub {name}: u32", result)
            self.assertIn(f"{name}={{}}", result)
            self.assertIn(f"self.{name},", result)
        self.assertIn("b't' if allow_outputs", result)
        self.assertIn("psram_start_us={psram_start}", result)

    def test_panel_work_overlaps_recovery_without_moving_pmu_or_asset_reads(self):
        source = '''    let mut power = power::Power::new(bus);
    boot_stage("PSRAM initialization");
    let memory = Psram::new(p.PSRAM, settings);
    let mut ledc = Ledc::new(p.LEDC);
    let mut panel = panel::Panel::new(
        spi, dc, cs, reset,
    );
    boot_stage("ST7789 initialized");
    draw_before_decode();
    decode_banks();
    let (boot_seed, default_palette) = boot_entropy(p.RNG, p.ADC1);
    let app = build_app(boot_seed, default_palette);
'''
        output = overlap_panel_startup(source)
        ordered = ("power::Power::new", "panel::Panel::begin", "Psram::new", "panel.wake_after_reset",
                   "boot_entropy", "panel.finish_waking", "draw_before_decode", "decode_banks", "build_app")
        self.assertEqual([output.index(item) for item in ordered], sorted(output.index(item) for item in ordered))

    def test_rom_preload_keeps_panel_deadlines_and_builds_app_after_bank_validation(self):
        panel = '''    let mut ledc = Ledc::new(p.LEDC);
    let mut panel = panel::Panel::new(
        spi, dc, cs, reset,
    );
'''
        source = SOURCE.replace('    boot_stage("ST7789 initialized");\n', panel + '    boot_stage("ST7789 initialized");\n')
        result = schedule_rom_preload(overlap_panel_startup(transform(source, True)))
        ordered = ("power::Power::new", "panel::Panel::begin", "PSRAM initialization",
                   "boot_entropy", "initialize_packed_banks_scheduled", "0 => sleep_out_at",
                   "panel.finish_waking", "panel.present(frame, false", "validate_banks()", "build_app(ptr")
        positions = [result.index(item) for item in ordered]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(result.count("panel.wake_after_reset"), 1)
        self.assertEqual(result.count("panel.finish_waking"), 1)

    def test_bad_inflate_cannot_publish_or_notify_the_panel(self):
        patch = (Path(__file__).resolve().parents[1] / "overlays/blackjack/runtime.patch").read_text()
        block = patch.split("+++ b/src/assets.rs\n", 1)[1].split(" fn u16_at", 1)[0]
        code = "".join(line[1:] for line in block.splitlines(keepends=True) if line.startswith(("+", " ")))
        loader = transform_packed_banks(code)
        loader = loader.replace('    include!("../assets/packed-banks.inc.rs");', '''    const STREAMS: [(&[u8], usize); 3] = [(&[1,2],2),(&[3,4],2),(&[5,6],2)];''')
        loader = loader.replace("unsafe { core::mem::transmute(0x4000084c_usize) }", "crate::copy_bank")
        harness = r'''
use std::sync::atomic::{AtomicBool, Ordering};
static CORRUPT: AtomicBool = AtomicBool::new(true);
unsafe extern "C" fn copy_bank(out: *mut u8, size: usize, encoded: *const u8, len: usize, flag: i32) -> usize {
    assert_eq!(size, len);
    assert_eq!(flag, 1);
    if *encoded == 3 && CORRUPT.load(Ordering::Relaxed) { return 0; }
    std::ptr::copy_nonoverlapping(encoded, out, size);
    size
}
fn main() {
    let boot = |expected: &[usize]| {
        let mut seen = Vec::new();
        let output = Box::leak(Box::new([0; PACKED_BANK_BYTES]));
        let ok = initialize_packed_banks_scheduled(output, |bank| {
            assert!(banks::sprites().is_empty());
            assert!(banks::fonts().is_empty());
            assert!(banks::audio().is_empty());
            seen.push(bank);
        });
        assert_eq!(seen, expected);
        ok
    };
    assert!(!boot(&[0]));
    assert!(banks::sprites().is_empty());
    CORRUPT.store(false, Ordering::Relaxed);
    assert!(boot(&[0, 1, 2]));
    assert_eq!(banks::sprites(), &[1, 2]);
    assert_eq!(banks::fonts(), &[3, 4]);
    assert_eq!(banks::audio(), &[5, 6]);
}
'''
        rustc = shutil.which("rustc") or str(Path.home() / ".cargo/bin/rustc")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "preload.rs"
            target = Path(directory) / "preload"
            source.write_text(loader + harness)
            subprocess.run([rustc, "--edition=2021", "-Dwarnings", "--cfg", 'feature="packed-banks"',
                            source, "-o", target], check=True)
            subprocess.run([target], check=True)


if __name__ == "__main__":
    unittest.main()
