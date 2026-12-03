"""Integrate the launcher without replacing standalone device initialization."""


def replace_once(source, anchor, replacement):
    if source.count(anchor) != 1:
        raise ValueError(f"Blackjack dual boot: expected one {anchor.strip()!r} anchor")
    return source.replace(anchor, replacement, 1)


def transform(text: str, boot_preferences=False) -> str:
    modules = "mod benchmark;\nmod dual_ota;\nmod loading;\nmod theme_handoff;\n"
    if boot_preferences:
        modules += "mod boot_preference;\nmod boot_preference_journal;\n"
    text = replace_once(text, "mod benchmark;\n", modules)
    stage = '    boot_stage("HAL initialized");\n'
    text = replace_once(text, stage, '    let launch_theme = theme_handoff::take();\n' + stage + '''    if launch_theme.is_some() {
        boot_stage("launcher palette received");
    }
''')

    capacity = "    assert!(len >= snap_offset + WIDTH * HEIGHT * 2);\n"
    text = replace_once(text, capacity, '''    let banks_offset = (snap_offset + WIDTH * HEIGHT * 2 + 63) & !63;
    let bank_bytes = stardust_blackjack::assets::PACKED_BANK_BYTES;
    assert!(len >= banks_offset + bank_bytes);
''')

    entropy = "    let (boot_seed, (felt, back)) = boot_entropy(p.RNG, p.ADC1);\n"
    app_end = '    boot_stage("App initialized in PSRAM");\n'
    if text.count(entropy) != 1 or text.count(app_end) != 1 or text.index(entropy) >= text.index(app_end):
        raise ValueError("Blackjack dual boot: cannot find the released app initialization block")
    start = text.index(entropy)
    end = text.index(app_end) + len(app_end)
    app_init = text[start:end].replace(entropy, '''    let (boot_seed, default_palette) = boot_entropy(p.RNG, p.ADC1);
    let (felt, back) = launch_theme.unwrap_or(default_palette);
''', 1)
    text = text[:start] + text[end:]

    # The display is ready here, so these frames cover asset decompression.
    # PSRAM, PMIC, I2C and backlight setup remain in the released source order.
    display = '    boot_stage("ST7789 initialized");\n'
    text = replace_once(text, display, display + '''    {
        // SAFETY: the capacity assertion covers two app slots, an aligned
        // snapshot frame and the separately reserved packed asset banks.
        let (frame, banks) = unsafe {
            (
                &mut *ptr.add(snap_offset).cast::<[u16; WIDTH * HEIGHT]>(),
                core::slice::from_raw_parts_mut(ptr.add(banks_offset), bank_bytes),
            )
        };
        loading::draw(frame, 30);
        panel.present(frame, false, || {});
        boot_stage("loading 30: decompressing assets");
        assert!(stardust_blackjack::assets::initialize_packed_banks(banks));
        assert!(stardust_blackjack::assets::validate_banks());
        loading::draw(frame, 75);
        panel.present(frame, false, || {});
        boot_stage("loading 75: starting fresh table");
    }
''' + app_init + '''    assert!(dual_ota::arm_dual_launcher(p.FLASH));
    boot_stage("Next reset returns to launcher");
''')
    audio = '    boot_stage("audio DMA initialized");\n'
    text = replace_once(text, audio, audio + '''    {
        let frame: &mut [u16; WIDTH * HEIGHT] = (&mut *snapshot).try_into().expect("snapshot size");
        loading::draw(frame, 100);
        panel.present(frame, false, || {});
    }
    boot_stage("loading 100: ready");
''')
    if boot_preferences:
        text = replace_once(text, "    assert!(dual_ota::arm_dual_launcher(p.FLASH));\n", '''    let mut dual_flash = dual_ota::storage(p.FLASH);
    assert!(dual_ota::arm_with_storage(&mut dual_flash));
    let boot_preference = boot_preference::selection(&mut dual_flash);
    if boot_preference.is_some() { boot_stage("DUAL PREFS DBP1"); }
    app.set_dual_boot_preference(boot_preference);
''')
        tick = "        app.tick(now);\n"
        text = replace_once(text, tick, tick + '''        if let Some(mode) = app.take_dual_boot_request() {
            let saved = boot_preference::save_selection(&mut dual_flash, mode);
            app.finish_dual_boot_request(saved);
        }
''')
    return text
