# ESP32-CAM RoverD

One GHCR container per AI-Thinker ESP32-CAM rover. The ESP32 is only a camera and PWM/GPIO hardware pipe. No setup AP, MRR logic or server-side USB flashing.

## Wiring
GPIO13 left continuous servo, GPIO14 right continuous servo, GPIO15 tilt servo, GPIO4 onboard LED. No SD card. GPIO15 is a strap pin; avoid external drive at reset. Separate adequately rated regulated servo power, common ground, 3.3 V-compatible signals. Disconnect servo power for flashing and lift wheels for testing.

## Install
Copy .env.example to .env, set ADMIN_PASSWORD and TLS_HOST to your browser-facing IP or hostname, then docker compose up -d. Open HTTPS port 8443 and trust its generated certificate (or use trusted reverse proxy HTTPS). Chrome/Chromium Web Serial also works through localhost port 8080.

In Firmware, enter maintenance, enter 2.4 GHz Wi-Fi SSID/password and the container host LAN IP/port (8080 by default), plug the USB serial adapter into the browser computer and click Build & flash. The installer writes precompiled firmware plus a personalized 4 KiB configuration partition at 0x310000 containing network credentials, a random authentication token, hostname and container address. No compiler is needed at runtime. The board connects on first boot. Release GPIO0 and reset if required. Container connection settings are saved after successful flashing. The ESP32 initiates separate authenticated outbound control and JPEG WebSockets to the container. No board IP, inbound board ports, mDNS or DHCP reservation is needed. Reserve the container host address or use a stable LAN DNS name. Set the MRR server and exit maintenance.

To change Wi-Fi or the container address, repeat Build & flash. There is no setup hotspot or provisioning web server. Wi-Fi credentials are present in ESP32 flash; physical access can expose them. Use trusted LANs. Container handles calibration, camera preview, encoding, management, logs and backup/restore. MRR TCP 65037 and RTSP 8554. Hardware watchdog stops wheels on stale snapshots after 750 ms. Neutral calibration is persisted on the board. The firmware does not implement audio, battery monitoring or docking.

## Builds
CI compiles firmware, tests Python, builds and smoke-tests the container, then publishes amd64/arm64 images to ghcr.io/legop3/esp32cam-roverd. Physical hardware verification remains required.
