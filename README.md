# ESP32-CAM RoverD

The AI-Thinker ESP32-CAM is a hardware pipe only. The GHCR container owns MRR registration, control translation, calibration, reconnects, configuration and H.264 encoding. One container per rover.

## Hardware

GPIO13 left continuous servo, GPIO14 right continuous servo, GPIO15 positional tilt servo, GPIO4 onboard headlight. No SD card. GPIO15 is a strap pin; do not drive it externally during boot. Separate regulated servo power sized for stall current, shared ground, compatible 3.3V signals. Lift wheels before testing; servos may twitch during reset. Physical power switch required.

## Flash once

Install PlatformIO, enter board flash mode and run:

    pio run -t upload
    pio device monitor

Release GPIO0 and reset after flashing. Serial prints the board's unique password. Join esp32-pipe-* AP with that password. Open http://192.168.4.1/ as admin with the same password and set Wi-Fi. Reserve the board's DHCP address. The board has no MRR address, identity or calibration settings.

## Container

    cp .env.example .env
    # set a strong ADMIN_PASSWORD
    docker compose up -d

Open http://CONTAINER_HOST:8080 as admin with ADMIN_PASSWORD. Configure board IP/password, MRR host, rover identity, wheel calibration and camera tilt. Save. The container directly connects to MRR port 65037 and publishes H.264 to port 8554. No separate relay.

The board accepts authenticated complete PWM snapshots at /output and serves MJPEG on :81/stream. Container repeats outputs every 150 ms; hardware stops wheels if no accepted snapshot for 750 ms. MRR disconnect stops wheels. Commands persist until replaced while the connection remains alive. Wheel speed is nominal, not measured. The pipe boots at 1500 us neutral until calibrated by the container. Use servos whose physical neutral is near 1500 us. HTTP and MRR are unencrypted; video is unauthenticated. Isolate on trusted rover LAN. No audio, battery, docking or OI hardware.

CI builds firmware and publishes amd64/arm64 images to ghcr.io/legop3/esp32cam-roverd:latest. Package visibility may need to be set public in GitHub. Hardware tests and MRR integration tests remain required. 

## Web interface and firmware

The Overview tab provides an encoder-derived preview and hardware diagnostics. Configuration covers networking, identity, wheel calibration, tilt and camera/encoder quality. Hardware test mode disconnects MRR and uses hold-to-run wheel buttons with a short timeout. Exit maintenance to resume normal operation.

Flash directly from the computer running Chrome/Chromium using the Firmware tab over HTTPS or localhost. Enter maintenance first and connect the local USB adapter. For plain HTTP LAN deployments use the public HTTPS installer at https://legop3.github.io/esp32cam-roverd/ (requires successful GitHub Pages deployment; select GitHub Actions as the Pages source if not already enabled). The public installer contains the latest main-branch firmware, while the dashboard installs the image bundled with its own container. No USB device mappings or privileged container access are needed. Disconnect servo power and enter the ESP32 bootloader as required. The installer uses ESP Web Tools from unpkg, requiring internet access. Firmware does not implement Improv Wi-Fi; use its setup AP.

## Recovery and diagnostics

The board advertises esp32-pipe-<MAC suffix>.local via mDNS; use the IP if multicast name resolution is unavailable from Docker. Setup AP returns after 30 seconds of Wi-Fi loss. The setup page can scan nearby SSIDs. The board retains last calibrated wheel neutral values for safe reboot. The dashboard exposes logs, backup/restore and container configuration reset. MRR management supports config.set only; Docker upgrades are managed by the deployment host. Camera preview remains available during maintenance. Video status is based on recent preview frames, not merely FFmpeg process existence. Health endpoint checks service liveness, not rover connectivity.
