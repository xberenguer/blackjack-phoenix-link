# Install StickS3 dual boot

Use this bundle on the **M5Stack StickS3 K150** with an ESP32-S3 and 8 MiB of flash. Check the model label before connecting it.

## First installation

1. Unzip the release and open a terminal in the extracted folder. If you downloaded `SHA256SUMS` alongside the ZIP, check the ZIP before extracting with `shasum -a 256 -c SHA256SUMS` on macOS or `sha256sum -c SHA256SUMS` on Linux. In the extracted folder, the included `SHA256SUMS` covers the individual files.
2. Install the tested flasher with `python -m pip install esptool==4.9.0`. Use `python3` if that is how you launch Python on your computer.
3. Connect the Stick with a USB data cable. Replace `PORT` in the commands below with your USB serial port, such as `/dev/cu.usbmodem1101`, `/dev/ttyACM0`, or `COM3`. Check that esptool reports an **ESP32-S3** and **8MB** of flash before continuing.

```sh
python -m esptool --chip esp32s3 --port PORT --before usb_reset --after no_reset flash_id
```

**Back up the existing firmware before switching projects.** This install changes the firmware and partition layout. A full backup can restore the previous layout, application and data. Choose an unused backup filename outside the extracted folder and keep the backup private.

```sh
python -m esptool --chip esp32s3 --port PORT --baud 921600 --before usb_reset --after no_reset read_flash 0x0 0x800000 ../before-dual-boot.bin
```

Flash the seven files with this single command. The offsets keep writes out of the new layout's NVS and Blackjack journal areas. A project with a different layout may store data within the written regions.

```sh
python -m esptool --chip esp32s3 --port PORT --baud 921600 --before usb_reset --after watchdog_reset write_flash --flash_mode keep --flash_freq keep --flash_size keep 0x0 bootloader.bin 0x8000 partitions.bin 0xe000 ota-factory.bin 0x10000 launcher-phoenix.bin 0x410000 blackjack.bin 0x616000 feature-music.bin 0x73c000 feature-atlas.bin
```

Esptool verifies the written data and restarts the device. Wait for the two-game selector. Tap grey to switch and blue to launch. Restart the Stick to return to the selector.

## Startup colour diagnostic

Green felt with magenta card backs identifies a failed launcher entropy read. It is separate from the successful startup colour draws, including the mystery pair. The selector passes the diagnostic colours into Blackjack for that launch; they are not saved as normal colour preferences.

## Restore the previous firmware

Use your backup only on the Stick it came from. Confirm the file is exactly 8,388,608 bytes before restoring.

```sh
python -m esptool --chip esp32s3 --port PORT --baud 921600 --before usb_reset --after watchdog_reset write_flash --flash_mode keep --flash_freq keep --flash_size keep 0x0 ../before-dual-boot.bin
```
