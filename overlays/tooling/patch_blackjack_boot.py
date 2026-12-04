"""Integrate the launcher without replacing standalone device initialization."""


def replace_once(source, anchor, replacement):
    if source.count(anchor) != 1:
        raise ValueError(f"Blackjack dual boot: expected one {anchor.strip()!r} anchor")
    return source.replace(anchor, replacement, 1)


def transform(text: str, boot_preferences=False) -> str:
    modules = "mod benchmark;\nmod dual_ota;\nmod loading;\nmod theme_handoff;\n"
    if boot_preferences:
        text = replace_once(text, '    esp_println::println!("STARDUST BOOT {stage}");\n',
                            '    esp_println::println!("STARDUST BOOT {stage} t_us={}", us());\n')
        modules += "mod boot_preference;\nmod boot_preference_journal;\nmod boot_preference_ota;\n"
    text = replace_once(text, "mod benchmark;\n", modules)
    stage = '    boot_stage("HAL initialized");\n'
    text = replace_once(text, stage, '    let launch_theme = theme_handoff::take();\n' + stage + '''    if launch_theme.is_some() {
        boot_stage("launcher palette received");
    }
''')

    host_reserve = "simulation_host::Host::reserve(ptr, len, snap_offset + WIDTH * HEIGHT * 2)"
    if host_reserve in text:
        text = replace_once(text, host_reserve, "simulation_host::Host::reserve(ptr, len, banks_offset + bank_bytes)")

    capacity = "    assert!(len >= snap_offset + WIDTH * HEIGHT * 2);\n"
    text = replace_once(text, capacity, '''    let banks_offset = (snap_offset + WIDTH * HEIGHT * 2 + 63) & !63;
    let bank_bytes = stardust_blackjack::assets::PACKED_BANK_BYTES;
    assert!(len >= banks_offset + bank_bytes);
    assert!(banks_offset + bank_bytes <= 0x600000, "decoded asset banks overlap high simulation reservation");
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
        text = replace_once(text, stage, stage + '''    let mut dual_flash = dual_ota::storage(p.FLASH);
    let (boot_preference, redirect) = boot_preference::resolve_start(&mut dual_flash, launch_theme.is_some());
    if redirect {
        boot_stage("saved boot choice redirects to factory");
        esp_hal::system::software_reset();
    }
    if boot_preference.is_some() { boot_stage("DUAL PREFS DBP1"); }
    if boot_preference == Some(1) && launch_theme.is_none() { boot_stage("direct Blackjack boot"); }
''')
        stamps = (
            ("    let launch_theme = theme_handoff::take();\n", "hal_us"),
            ("    if boot_preference == Some(1) && launch_theme.is_none() { boot_stage(\"direct Blackjack boot\"); }\n", "route_us"),
            ("    let mut power = power::Power::new(bus);\n", "power_us"),
            ('    boot_stage("PSRAM initialization");\n', "psram_start_us"),
            ("    let (ptr, len) = memory.raw_parts();\n", "psram_us"),
            (display, "panel_us"),
            (app_end, "game_us"),
            (audio, "audio_us"),
        )
        for anchor, name in stamps:
            text = replace_once(text, anchor, anchor + f"    let boot_{name} = us() as u32;\n")
        text = replace_once(text, '''    assert!(dual_ota::arm_dual_launcher(p.FLASH));
    boot_stage("Next reset returns to launcher");
''', '''
    app.set_dual_boot_preference(boot_preference);
''')
        text = replace_once(text, display, display + "    let (boot_first_us, boot_assets_us);\n")
        first_frame = '        boot_stage("loading 30: decompressing assets");\n'
        assets = "        assert!(stardust_blackjack::assets::validate_banks());\n"
        text = replace_once(text, first_frame, "        boot_first_us = us() as u32;\n" + first_frame)
        text = replace_once(text, assets, assets + "        boot_assets_us = us() as u32;\n")
        debug = "    let mut debug = usb::Debug::new(UsbSerialJtag::new(p.USB_DEVICE));\n"
        text = replace_once(text, debug, debug + """    debug.boot_first_us = boot_first_us;
    debug.boot_assets_us = boot_assets_us;
    debug.boot_substages = [boot_hal_us, boot_route_us, boot_power_us, boot_psram_start_us,
                            boot_psram_us, boot_panel_us, boot_game_us, boot_audio_us];
""")
        ready = '    boot_stage("loading 100: ready");\n'
        text = replace_once(text, ready, ready + '''    if boot_preference == Some(1) && !boot_preference::confirm_start(&mut dual_flash) {
        boot_stage("saved boot route will be retried");
    }
''')
        frame = "            debug.push_us = us() - t;\n"
        text = replace_once(text, frame, frame + '''            if debug.frames == 0 {
                debug.boot_ready_us = us() as u32;
                boot_stage("Blackjack ready");
            }
''')
        for percent in (75, 100):
            previous = f"        loading::draw(frame, {percent});\n        panel.present(frame, false, || {{}});\n"
            refresh = f"        loading::update_bar(frame, {percent});\n        panel.present_area(frame, loading::BAR, || {{}});\n"
            text = replace_once(text, previous, refresh)
        tick = "        app.tick(now);\n"
        text = replace_once(text, tick, tick + '''        if let Some(mode) = app.take_dual_boot_request() {
            let saved = boot_preference::save_selection(&mut dual_flash, mode);
            app.finish_dual_boot_request(saved);
        }
''')
    return text


def overlap_panel_startup(text: str) -> str:
    """Use the unchanged LCD recovery intervals for independent startup work."""
    psram = '    boot_stage("PSRAM initialization");\n'
    display = "    let mut ledc = Ledc::new(p.LEDC);\n"
    panel_ready = '    boot_stage("ST7789 initialized");\n'
    entropy = "    let (boot_seed, default_palette) = boot_entropy(p.RNG, p.ADC1);\n"
    anchors = (psram, display, panel_ready, entropy)
    if any(text.count(anchor) != 1 for anchor in anchors):
        raise ValueError("Blackjack dual boot: unexpected panel or memory initialization sequence")
    before_psram, before_display, before_ready, before_entropy = (text.index(anchor) for anchor in anchors)
    if not before_psram < before_display < before_ready < before_entropy:
        raise ValueError("Blackjack dual boot: startup interval order changed")
    memory = text[before_psram:before_display]
    reset = text[before_display:before_ready]
    reset = replace_once(reset, "    let mut panel = panel::Panel::new(\n",
                         "    let (mut panel, lcd_reset_at) = panel::Panel::begin(\n")
    text = replace_once(text, entropy, "")
    return (text[:before_psram] + reset + memory
            + "    let lcd_sleep_out_at = panel.wake_after_reset(lcd_reset_at);\n"
            + entropy
            + "    panel.finish_waking(lcd_sleep_out_at);\n"
            + text[before_ready:])


def schedule_rom_preload(text: str) -> str:
    """Schedule the verified sprite and font inflates inside the panel waits."""
    text = replace_once(text, '''    let lcd_sleep_out_at = panel.wake_after_reset(lcd_reset_at);
    let (boot_seed, default_palette) = boot_entropy(p.RNG, p.ADC1);
    panel.finish_waking(lcd_sleep_out_at);
    boot_stage("ST7789 initialized");
    let (boot_first_us, boot_assets_us);
    let boot_panel_us = us() as u32;
''', '''    let (boot_seed, default_palette) = boot_entropy(p.RNG, p.ADC1);
    let mut boot_first_us = 0;
    let boot_assets_us;
    let mut boot_panel_us = 0;
''')
    return replace_once(text, '''        loading::draw(frame, 30);
        panel.present(frame, false, || {});
        boot_first_us = us() as u32;
        boot_stage("loading 30: decompressing assets");
        assert!(stardust_blackjack::assets::initialize_packed_banks(banks));
''', '''        let mut sleep_out_at = None;
        assert!(stardust_blackjack::assets::initialize_packed_banks_scheduled(banks, |bank| {
            match bank {
                0 => sleep_out_at = Some(panel.wake_after_reset(lcd_reset_at)),
                1 => {
                    panel.finish_waking(sleep_out_at.expect("panel reset completed"));
                    boot_stage("ST7789 initialized");
                    boot_panel_us = us() as u32;
                    loading::draw(frame, 30);
                    panel.present(frame, false, || {});
                    boot_first_us = us() as u32;
                    boot_stage("loading 30: decompressing audio");
                }
                _ => {}
            }
        }));
''')


def transform_packed_banks(text: str) -> str:
    text = replace_once(text, "    pub fn initialize(destination: &'static mut [u8]) -> bool {\n", '''    pub fn initialize(destination: &'static mut [u8]) -> bool {
        initialize_scheduled(destination, |_| {})
    }

    /// Notify panel startup after each successful inflate. The bank accessors
    /// keep returning empty slices until all three buffers have been verified.
    pub fn initialize_scheduled(
        destination: &'static mut [u8],
        mut completed: impl FnMut(usize),
    ) -> bool {
''')
    text = replace_once(text, "        for (source, size) in STREAMS {\n",
                        "        for (index, (source, size)) in STREAMS.into_iter().enumerate() {\n")
    text = replace_once(text, '''            if decoded != size {
                return false;
            }
            offset += size;
''', '''            if decoded != size {
                return false;
            }
            offset += size;
            completed(index);
''')
    return replace_once(text, "pub use banks::{BYTES as PACKED_BANK_BYTES, initialize as initialize_packed_banks};\n", '''pub use banks::{
    BYTES as PACKED_BANK_BYTES, initialize as initialize_packed_banks,
    initialize_scheduled as initialize_packed_banks_scheduled,
};
''')


def transform_usb(text: str) -> str:
    members = "    pub push_us: u64,\n"
    values = "            push_us: 0,\n"
    timings = ("boot_first_us", "boot_assets_us", "boot_ready_us")
    text = replace_once(text, members, members + "".join(f"    pub {name}: u32,\n" for name in timings))
    text = replace_once(text, values, values + "".join(f"            {name}: 0,\n" for name in timings))
    text = replace_once(text, 'menu_key={}"', 'menu_key={} ' + " ".join(f"{name}={{}}" for name in timings) + '"')
    text = replace_once(text, "            menu_key\n", "            menu_key,\n" +
                        "".join(f"            self.{name},\n" for name in timings))
    text = replace_once(text, members, members + "    pub boot_substages: [u32; 8],\n")
    text = replace_once(text, values, values + "            boot_substages: [0; 8],\n")
    command = "                b'b' => Some(Event::Tap(Key::Blue)),\n"
    return replace_once(text, command, '''                b't' if allow_outputs => {
                    let [hal, route, power, psram_start, psram, panel, game, audio] = self.boot_substages;
                    let mut status = String::<240>::new();
                    let _ = writeln!(status, "STARDUST boot_timing hal_us={hal} route_us={route} power_us={power} psram_start_us={psram_start} psram_us={psram} panel_us={panel} game_us={game} audio_us={audio}");
                    self.queue(&status);
                    None
                }
''' + command)


def transform_panel(text: str) -> str:
    hardware = "        reset.set_low();\n        d.delay_millis(10);\n        reset.set_high();\n        d.delay_millis(120);\n"
    wake = "        s.cmd(0x11, &[]);\n        d.delay_millis(120);\n"
    on = "        s.cmd(0x29, &[]);\n        d.delay_millis(20);\n"
    duplicate = "        s.cmd(0x01, &[]);\n        d.delay_millis(150);\n"
    if any(text.count(anchor) != 1 for anchor in (hardware, wake, on)):
        raise ValueError("Blackjack dual boot: unexpected hardware panel reset or wake timing")
    if "s.cmd(0x01," in text:
        text = replace_once(text, duplicate + wake, wake)
    return text


def transform_panel_boot_bar(text: str) -> str:
    text = transform_panel(text)
    text = replace_once(text, "        flipped: bool,\n        mut service: impl FnMut(),\n",
                        "        flipped: bool,\n        service: impl FnMut(),\n")
    text = replace_once(text, '''        // Memory offsets rotate with MADCTL. 240 rows begin at40; narrow axis at52/53.
        let y = if flipped { 52u16 } else { 53u16 };
        self.cmd(0x2a, &[0, 40, 1, 23]);
        let end = y + HEIGHT as u16 - 1;
        self.cmd(0x2b, &[0, y as u8, (end >> 8) as u8, end as u8]);
''', '''        self.present_area(pixels, [0, 0, WIDTH, HEIGHT], service);
    }

    pub(super) fn present_area(
        &mut self,
        pixels: &[u16; WIDTH * HEIGHT],
        area: [usize; 4],
        mut service: impl FnMut(),
    ) {
        let [x, y, width, height] = area;
        let left = (x as u16 + 40).to_be_bytes();
        let right = (x as u16 + 39 + width as u16).to_be_bytes();
        let top = y as u16 + if self.flipped { 52 } else { 53 };
        let bottom = (top + height as u16 - 1).to_be_bytes();
        let top = top.to_be_bytes();
        self.cmd(0x2a, &[left[0], left[1], right[0], right[1]]);
        self.cmd(0x2b, &[top[0], top[1], bottom[0], bottom[1]]);
''')
    text = replace_once(text, "        for r in pixels.chunks_exact(WIDTH) {\n", '''        for y in y..y + height {
            let start = y * WIDTH + x;
            let r = &pixels[start..start + width];
''')
    return replace_once(text, '            self.spi.write(&row).expect("ST7789 SPI transfer");',
                        '            self.spi.write(&row[..width * 2]).expect("ST7789 SPI transfer");')


def transform_panel_schedule(text: str) -> str:
    text = transform_panel_boot_bar(text)
    text = replace_once(text, "gpio::Output, spi::master::Spi};\n",
                        "gpio::Output, spi::master::Spi, time::Instant};\n")
    text = replace_once(text, "    pub fn new(\n", "    pub fn begin(\n")
    text = replace_once(text, '''    ) -> Self {
        let d = Delay::new();
        reset.set_low();
        d.delay_millis(10);
        reset.set_high();
        d.delay_millis(120);
        let mut s = Self {
            spi,
            dc,
            cs,
            flipped: false,
        };
        s.cmd(0x11, &[]);
        d.delay_millis(120);
''', '''    ) -> (Self, Instant) {
        reset.set_low();
        Delay::new().delay_millis(10);
        reset.set_high();
        let released_at = Instant::now();
        (Self { spi, dc, cs, flipped: false }, released_at)
    }

    pub fn wake_after_reset(&mut self, released_at: Instant) -> Instant {
        Self::wait_recovery(released_at);
        self.cmd(0x11, &[]);
        Instant::now()
    }

    pub fn finish_waking(&mut self, sleep_out_at: Instant) {
        Self::wait_recovery(sleep_out_at);
        let s = self;
''')
    return replace_once(text, '''        d.delay_millis(20);
        s
    }
''', '''        Delay::new().delay_millis(20);
    }

    fn wait_recovery(started_at: Instant) {
        let remaining = 120_000u64.saturating_sub(started_at.elapsed().as_micros());
        if remaining != 0 {
            Delay::new().delay_micros(remaining as u32);
        }
    }
''')
