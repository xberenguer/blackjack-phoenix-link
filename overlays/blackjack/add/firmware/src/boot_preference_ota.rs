//! ESP-IDF 4.4 OTA selector for the exact one-slot StickS3 dual layout.
use crate::boot_preference_journal::Flash;

const ADDRESSES: [u32; 2] = [0xe000, 0xf000];
const ENTRY: usize = 32;
const CRC_OFFSET: usize = 28;

#[derive(Default)]
#[repr(align(4))]
struct SelectEntry([u8; ENTRY]);

fn seq_checksum(sequence: &[u8]) -> u32 {
    // ESP-IDF uses esp_rom_crc32_le(UINT32_MAX, sequence, 4).
    let mut crc = 0u32;
    for &byte in sequence {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
        }
    }
    !crc
}

impl SelectEntry {
    fn sequence(&self) -> Option<u32> {
        let sequence = self.0[..4].try_into().expect("OTA sequence");
        let checksum = self.0[CRC_OFFSET..].try_into().expect("OTA checksum");
        // The pinned table has exactly one OTA slot. Any valid OTA entry
        // selects it, irrespective of the current sequence number.
        let valid = u32::from_le_bytes(sequence) != u32::MAX
            && !matches!(self.state(), 3 | 4)
            && u32::from_le_bytes(checksum) == seq_checksum(&sequence);
        valid.then(|| u32::from_le_bytes(sequence))
    }

    fn state(&self) -> u32 {
        u32::from_le_bytes(self.0[24..28].try_into().expect("OTA state"))
    }

    fn confirmed(&self) -> bool {
        matches!(self.state(), 2 | u32::MAX)
    }

    fn ota0(sequence: u32) -> Self {
        let mut entry = Self([0xff; ENTRY]);
        entry.0[..4].copy_from_slice(&sequence.to_le_bytes());
        entry.0[24..28].copy_from_slice(&2u32.to_le_bytes()); // ESP_OTA_IMG_VALID
        let checksum = seq_checksum(&entry.0[..4]);
        entry.0[CRC_OFFSET..].copy_from_slice(&checksum.to_le_bytes());
        entry
    }
}

fn read(flash: &mut impl Flash) -> Option<[SelectEntry; 2]> {
    let mut entries = [SelectEntry::default(), SelectEntry::default()];
    for (entry, address) in entries.iter_mut().zip(ADDRESSES) {
        if !flash.read(address, &mut entry.0) { return None }
    }
    Some(entries)
}

fn active(entries: &[SelectEntry; 2]) -> Option<(usize, u32)> {
    let first = entries[0].sequence();
    let second = entries[1].sequence();
    match (first, second) {
        (Some(a), Some(b)) if a >= b => Some((0, a)),
        (_, Some(b)) => Some((1, b)),
        (Some(a), None) => Some((0, a)),
        _ => None,
    }
}

pub fn select(flash: &mut impl Flash, blackjack: bool) -> bool {
    let Some(entries) = read(flash) else { return false };
    let current = active(&entries);
    if blackjack {
        if current.is_some_and(|(slot, _)| entries[slot].confirmed()) { return true }
        // The factory ESP-IDF writer may leave NEW/PENDING_VERIFY. Confirm
        // only after the Rust app is running, preserving the previous entry
        // until the replacement can be read back.
        let slot = current.map_or(0, |(slot, _)| 1 - slot);
        let sequence = current.map_or(1, |(_, seq)| seq.saturating_add(1).min(u32::MAX - 1));
        let entry = SelectEntry::ota0(sequence);
        let address = ADDRESSES[slot];
        if !flash.erase_sector(address)
            || !flash.write(address, &entry.0[..CRC_OFFSET])
            || !flash.write(address + CRC_OFFSET as u32, &entry.0[CRC_OFFSET..])
        { return false }
        let mut checked = SelectEntry::default();
        if !flash.read(address, &mut checked.0) || checked.0 != entry.0 { return false }
        if current == Some((0, sequence)) && !flash.erase_sector(ADDRESSES[0]) { return false }
    } else {
        if current.is_none() { return true }
        for (entry, address) in entries.iter().zip(ADDRESSES) {
            if entry.sequence().is_some() && !flash.erase_sector(address) { return false }
        }
    }
    read(flash).is_some_and(|entries| {
        if blackjack {
            active(&entries).is_some_and(|(slot, _)| entries[slot].confirmed())
        } else {
            active(&entries).is_none()
        }
    })
}
