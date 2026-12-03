//! Restore the factory launcher as the next boot target, leaving game data alone.
use esp_storage::{Flash, FlashStorage};

#[repr(align(4))]
struct Aligned<const N: usize>([u8; N]);

pub fn arm_dual_launcher(flash: Flash<'static>) -> bool {
    arm_with_storage(&mut storage(flash))
}

pub fn storage(flash: Flash<'static>) -> FlashStorage<'static> {
    FlashStorage::new(flash).multicore_auto_park()
}

pub fn arm_with_storage(flash: &mut FlashStorage<'_>) -> bool {
    const PARTITION_TABLE: u32 = 0x8000;
    const OTA_START: u32 = 0xe000;
    const OTA_END: u32 = 0x10000;
    let mut entries = Aligned([0; 128]);
    if let Err(error) = flash.read_nor(PARTITION_TABLE, &mut entries.0) {
        esp_println::println!("DUAL partition read failed {:?}", error);
        return false;
    }
    let entry_is = |entry: &[u8], kind: [u8; 2], at: u32, label: &[u8]| {
        entry[..2] == [0xaa, 0x50]
            && entry[2..4] == kind
            && entry[4..8] == at.to_le_bytes()
            && entry[12..12 + label.len()] == *label
            && entry[28..32] == [0; 4]
    };
    let ota = &entries.0[32..64];
    if !entry_is(ota, [1, 0], OTA_START, b"otadata\0")
        || ota[8..12] != (OTA_END - OTA_START).to_le_bytes()
        || !entry_is(&entries.0[64..96], [0, 0], 0x10000, b"dual_menu\0")
        || !entry_is(&entries.0[96..128], [0, 0x10], 0x410000, b"blackjack\0")
    {
        esp_println::println!("DUAL map mismatch {:02x?}", entries.0);
        return false;
    }
    // The standard bootloader chooses the factory app when both OTA
    // records are erased. The running Blackjack image stays mapped.
    match flash.erase(OTA_START, OTA_END) {
        Ok(()) => true,
        Err(error) => {
            esp_println::println!("DUAL OTA reset failed {:?}", error);
            false
        }
    }
}
