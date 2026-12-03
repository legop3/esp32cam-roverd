# ESP32-CAM RoverD

One GHCR container per AI-Thinker ESP32-CAM rover. The ESP32 is only a camera and PWM/GPIO hardware pipe. No setup AP, MRR logic or server-side USB flashing.

## Wiring
GPIO13 left continuous servo, GPIO14 right continuous servo, GPIO15 tilt servo, GPIO4 onboard LED. No SD card. GPIO15 is a strap pin; avoid external drive at reset. Separate adequately rated regulated servo power, common ground, 3.3 V-compatible signals. Disconnect servo power for flashing and lift wheels for testing.

## Install
Run `docker compose up -d` from the repository. No .env file, password or environment variables are required. Open `http://SERVER-IP:8080` for configuration. For USB flashing, Chrome/Chromium requires a secure context: use trusted HTTPS (port 8443 or an existing HTTPS reverse proxy), or access port 8080 through localhost (including an SSH port forward). The automatically generated certificate defaults to localhost; for remote HTTPS you may optionally supply TLS_HOST and trust the certificate, or supply your own TLS_CERT and TLS_KEY. The UI is unauthenticated by default: keep it on a trusted LAN and do not expose its ports publicly. ADMIN_PASSWORD remains an optional environment setting for installations that need authentication. ESP32 pairing tokens are generated automatically.

In Firmware, enter maintenance, enter 2.4 GHz Wi-Fi SSID/password and the container host LAN IP/port (8080 by default), plug the USB serial adapter into the browser computer and click Build & flash. The installer writes precompiled firmware plus a personalized 4 KiB configuration partition at 0x310000 containing network credentials, a random authentication token, hostname and container address. No compiler is needed at runtime. The board connects on first boot. Release GPIO0 and reset if required. Container connection settings are saved after successful flashing. The ESP32 initiates separate authenticated outbound control and JPEG WebSockets to the container. No board IP, inbound board ports, mDNS or DHCP reservation is needed. Reserve the container host address or use a stable LAN DNS name. Set the MRR server and exit maintenance.

Alternatively, use **Download personalized firmware** in the Firmware tab over ordinary HTTP, including Firefox. The downloaded binary contains the bootloader, partition table, application and personalized configuration; the container saves its matching pairing token at download time. This replaces any existing board pairing. Flash from the download directory with esptool 4.x:

```bash
esptool --chip esp32 --port /dev/ttyUSB0 --baud 115200 write_flash 0x0 esp32cam-roverd.bin
```

For manual bootloader entry hold IO0, tap RST, release IO0 and add `--before no_reset` before `write_flash`. Reset after flashing. The image contains Wi-Fi credentials and overwrites existing ESP32 firmware/settings.

To change Wi-Fi or the container address, repeat Build & flash. There is no setup hotspot or provisioning web server. Wi-Fi credentials are present in ESP32 flash; physical access can expose them. Use trusted LANs. Container handles calibration, camera preview, encoding, management, logs and backup/restore. MRR TCP 65037 and RTSP 8554. Hardware watchdog stops wheels on stale snapshots after 750 ms. Neutral calibration is persisted on the board. The firmware does not implement audio, battery monitoring or docking.

## Builds
CI compiles firmware, tests Python, builds and smoke-tests the container, then publishes amd64/arm64 images to ghcr.io/legop3/esp32cam-roverd. Physical hardware verification remains required.
