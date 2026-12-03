//! Shared DBP1 preference journal used by both StickS3 dual-boot games.

pub const SECTORS: [u32; 2] = [0x7fe000, 0x7ff000];
pub const SECTOR_BYTES: u32 = 4096;
const MAGIC: u32 = u32::from_le_bytes(*b"DBP1");
const COMMITTED: u32 = u32::from_le_bytes(*b"CMIT");
const COMMIT_OFFSET: usize = 28;

#[repr(align(4))]
#[derive(Default)]
pub struct Record(pub [u8; 32]);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Choice {
    pub mode: u8,
    pub generation: u32,
    pub slot: usize,
}

pub trait Flash {
    fn read(&mut self, address: u32, bytes: &mut [u8]) -> bool;
    fn erase_sector(&mut self, address: u32) -> bool;
    fn write(&mut self, address: u32, bytes: &[u8]) -> bool;
}

fn word(record: &Record, offset: usize) -> u32 {
    u32::from_le_bytes(record.0[offset..offset + 4].try_into().expect("record word"))
}

fn set_word(record: &mut Record, offset: usize, value: u32) {
    record.0[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
}

fn crc32(record: &Record) -> u32 {
    let mut crc = u32::MAX;
    for &byte in &record.0[..24] {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
        }
    }
    !crc
}

pub fn encode(mode: u8, generation: u32) -> Record {
    let mut record = Record::default();
    set_word(&mut record, 0, MAGIC);
    record.0[4] = 1;
    record.0[5] = mode;
    set_word(&mut record, 8, generation);
    let checksum = crc32(&record);
    set_word(&mut record, 24, checksum);
    set_word(&mut record, COMMIT_OFFSET, COMMITTED);
    record
}

fn decode(record: &Record, slot: usize) -> Option<Choice> {
    let mode = record.0[5];
    let valid = word(record, 0) == MAGIC
        && record.0[4] == 1
        && mode <= 2
        && record.0[6..8].iter().chain(&record.0[12..24]).all(|&byte| byte == 0)
        && word(record, COMMIT_OFFSET) == COMMITTED
        && word(record, 24) == crc32(record);
    valid.then(|| Choice { mode, generation: word(record, 8), slot })
}

pub fn choose(first: &Record, second: &Record) -> Option<Choice> {
    let a = decode(first, 0);
    let b = decode(second, 1);
    match (a, b) {
        (Some(a), Some(b)) => match a.generation.wrapping_sub(b.generation) {
            0 => (a.mode == b.mode).then_some(a),
            0x8000_0000 => None,
            delta if delta < 0x8000_0000 => Some(a),
            _ => Some(b),
        },
        _ => a.or(b),
    }
}

fn read_records(flash: &mut impl Flash) -> Option<[Record; 2]> {
    let mut first = Record::default();
    let mut second = Record::default();
    if flash.read(SECTORS[0], &mut first.0) && flash.read(SECTORS[1], &mut second.0) {
        Some([first, second])
    } else {
        None
    }
}

pub fn read_mode(flash: &mut impl Flash) -> u8 {
    read_records(flash).and_then(|[first, second]| choose(&first, &second)).map_or(0, |choice| choice.mode)
}

pub fn save(flash: &mut impl Flash, mode: u8) -> bool {
    let Some([first, second]) = read_records(flash) else { return false };
    if mode > 2 { return false }
    let old = choose(&first, &second);
    if old.map_or(0, |choice| choice.mode) == mode { return true }

    let slot = usize::from(old.is_some_and(|choice| choice.slot == 0));
    let predecessor = old.or_else(|| decode(&second, 1));
    let generation = predecessor.map_or(0, |choice| choice.generation.wrapping_add(1));
    let address = SECTORS[slot];
    let record = encode(mode, generation);
    if !flash.erase_sector(address)
        || !flash.write(address, &record.0[..COMMIT_OFFSET])
        || !flash.write(address + COMMIT_OFFSET as u32, &record.0[COMMIT_OFFSET..])
    { return false }

    read_records(flash).and_then(|[first, second]| choose(&first, &second))
        == Some(Choice { mode, generation, slot })
}
