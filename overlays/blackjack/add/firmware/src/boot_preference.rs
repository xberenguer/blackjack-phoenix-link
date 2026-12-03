use esp_storage::FlashStorage;

use crate::boot_preference_journal::{self as journal, Flash, SECTOR_BYTES};
use crate::boot_preference_ota as ota;

const DUAL_MAP_PREFIX: &[u8] = include_bytes!("boot_preference_map.bin");

#[repr(align(4))]
struct AlignedPage([u8; 128]);

impl Flash for FlashStorage<'_> {
    fn read(&mut self, address: u32, bytes: &mut [u8]) -> bool {
        self.read_nor(address, bytes).is_ok()
    }

    fn erase_sector(&mut self, address: u32) -> bool {
        self.erase(address, address + SECTOR_BYTES).is_ok()
    }

    fn write(&mut self, address: u32, bytes: &[u8]) -> bool {
        self.write_nor(address, bytes).is_ok()
    }
}

pub fn exact_dual_layout(flash: &mut FlashStorage<'_>) -> bool {
    if flash.capacity() != 0x80_0000 { return false }
    let mut page = AlignedPage([0; 128]);
    for offset in (0..SECTOR_BYTES as usize).step_by(page.0.len()) {
        if flash.read_nor(0x8000 + offset as u32, &mut page.0).is_err() {
            return false;
        }
        for (i, byte) in page.0.iter().copied().enumerate() {
            if byte != DUAL_MAP_PREFIX.get(offset + i).copied().unwrap_or(0xff) { return false }
        }
    }
    true
}

pub fn selection(flash: &mut FlashStorage<'_>) -> Option<u8> {
    exact_dual_layout(flash).then(|| journal::read_mode(flash))
}

pub fn save_selection(flash: &mut FlashStorage<'_>, mode: u8) -> bool {
    if !exact_dual_layout(flash) || !journal::save(flash, mode) { return false }
    // DBP1 is the committed choice. A lost OTA write is repaired by the app
    // reached on the next boot; it does not roll back that choice.
    if !ota::select(flash, mode == 1) {
        esp_println::println!("DUAL BOOT route will be retried at startup");
    }
    true
}

pub fn resolve_start(flash: &mut FlashStorage<'_>, launcher_handoff: bool) -> (Option<u8>, bool) {
    let mode = selection(flash);
    let Some(0 | 2) = mode else { return (mode, false) };
    let route_ok = ota::select(flash, false);
    (mode, route_ok && (mode == Some(2) || !launcher_handoff))
}

pub fn confirm_start(flash: &mut FlashStorage<'_>) -> bool {
    selection(flash) == Some(1) && ota::select(flash, true)
}
