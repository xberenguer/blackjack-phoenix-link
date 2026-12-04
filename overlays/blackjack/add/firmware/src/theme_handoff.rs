//! One-time appearance handoff from the factory launcher. No flash writes.

#[cfg(target_arch = "xtensa")]
const SLOT: usize = 0x5000_1ff0;
const MAGIC: u32 = 0x4254_4d31;

fn decode([magic, payload, inverse, guard]: [u32; 4]) -> Option<(u8, u8)> {
    if magic != MAGIC || inverse != !payload || guard != !MAGIC || payload >> 16 != 0 {
        return None;
    }
    let felt = payload as u8;
    let back = (payload >> 8) as u8;
    ((felt < 4 && back < 4) || (felt == 4 && back == 4) || (felt == 2 && back == 4))
        .then_some((felt, back))
}

#[cfg(target_arch = "xtensa")]
pub fn take() -> Option<(u8, u8)> {
    use core::ptr::{read_volatile, without_provenance_mut, write_volatile};
    use core::sync::atomic::{Ordering, fence};
    use esp_hal::{rtc_cntl::SocResetReason, system::reset_reason};

    let slot = without_provenance_mut::<u32>(SLOT);
    let mut words = [0; 4];
    // SAFETY: this aligned ESP32-S3 RTC slow SRAM range is reserved by
    // verify_theme_handoff.py. The launcher has stopped before this access.
    unsafe {
        for (index, word) in words.iter_mut().enumerate() {
            *word = read_volatile(slot.wrapping_add(index));
        }
        for index in 0..words.len() {
            write_volatile(slot.wrapping_add(index), 0);
        }
    }
    fence(Ordering::SeqCst);
    if matches!(reset_reason(), Some(SocResetReason::CpuSw | SocResetReason::CoreSw)) {
        decode(words)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::{MAGIC, decode};

    fn record(felt: u8, back: u8) -> [u32; 4] {
        let payload = u32::from(felt) | (u32::from(back) << 8);
        [MAGIC, payload, !payload, !MAGIC]
    }

    #[test]
    fn valid_standard_pairs_mystery_and_diagnostic_failure_pair() {
        for felt in 0..=5 {
            for back in 0..=5 {
                let valid = (felt < 4 && back < 4) || (felt == 4 && back == 4) || (felt == 2 && back == 4);
                assert_eq!(decode(record(felt, back)), valid.then_some((felt, back)));
            }
        }
    }

    #[test]
    fn missing_record_and_single_bit_damage_are_rejected() {
        assert_eq!(decode([0; 4]), None);
        for bit in 0..128 {
            let mut words = record(4, 4);
            words[bit / 32] ^= 1 << (bit % 32);
            assert_eq!(decode(words), None);
        }
    }
}
