use stardust_blackjack::canvas::{HEIGHT, WIDTH};

// Match the launcher splash so the bar stays in place across the boot handoff.
const TITLE: [[u8; 7]; 7] = [
    [16, 16, 16, 16, 16, 16, 31],
    [14, 17, 17, 17, 17, 17, 14],
    [14, 17, 17, 31, 17, 17, 17],
    [30, 17, 17, 17, 17, 17, 30],
    [14, 4, 4, 4, 4, 4, 14],
    [17, 25, 21, 19, 17, 17, 17],
    [14, 17, 16, 23, 17, 17, 14],
];
const BACKGROUND: u16 = 0x0863;
const TEXT: u16 = 0xde7d;
const TRACK: u16 = 0x2947;
const PROGRESS: u16 = 0xb7d2;
pub(super) const BAR: [usize; 4] = [66, 76, 108, 6];

pub(super) fn draw(frame: &mut [u16; WIDTH * HEIGHT], percent: usize) {
    frame.fill(BACKGROUND);
    for (letter, glyph) in TITLE.iter().enumerate() {
        for (row, bits) in glyph.iter().enumerate() {
            for column in 0..5 {
                if bits & (16 >> column) != 0 {
                    let x = 79 + letter * 12 + column * 2;
                    let y = 44 + row * 2;
                    for line in y..y + 2 {
                        frame[line * WIDTH + x..line * WIDTH + x + 2].fill(TEXT);
                    }
                }
            }
        }
    }
    update_bar(frame, percent);
}

pub(super) fn update_bar(frame: &mut [u16; WIDTH * HEIGHT], percent: usize) {
    let [x, y, width, height] = BAR;
    let filled = width * percent / 100;
    for line in y..y + height {
        let start = line * WIDTH + x;
        frame[start..start + width].fill(TRACK);
        frame[start..start + filled].fill(PROGRESS);
    }
}
