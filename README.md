# ESP32-CAM RoverD

AI-Thinker classic ESP32-CAM with OV2640. Native MRR control on TCP 65037, JPEG video on TCP 81 with a network-side H.264 relay.

| Function | GPIO |
|---|---|
| Left continuous servo | 13 |
| Right continuous servo | 14 |
| Position servo | 15 |
| Onboard white LED | 4 |

Do not use microSD. GPIO15 is a boot strap pin; avoid external pull-downs. Power servos from a regulated supply sized for simultaneous stall current, connect grounds, never use the board's 3.3V rail. Verify 3.3V signal compatibility. Raise wheels before first power-up. Use an accessible power switch.

## Install

Install PlatformIO and connect a 3.3V logic USB UART with adequate board power. Hold GPIO0 low for upload, release and reset afterward.

    pio run -t upload
    pio device monitor

Serial prints the randomly generated admin/AP password. Join the esp32cam-* setup AP and open http://192.168.4.1/ (username admin). Configure WiFi, MRR hostname/IP, identity and wheel neutral/span/inversion. Save and reboot. Locate DHCP address on router. Calibrate neutral with wheels lifted. Right wheel inverted by default. Nominal mm/s is not measured. Tilt is -45..45 degrees, 1000..2000 us. Motor PWM uses separate low-speed LEDC timer from camera clock. Independent 1.5 s deadman requires repeated drive commands; verify MRR sends them. Disconnect stops motion. Network interfaces are intended for isolated trusted networks: HTTP Basic authentication for configuration, unencrypted control, unauthenticated video. 

## Video

Reserve board DHCP address. On a network host that reaches board and MRR:

    cd relay
    cp .env.example .env
    # Edit .env with board IP, MRR IP and exact rover name
    docker compose up -d

One MJPEG client at a time at http://BOARD_IP:81/stream. Relay publishes H.264 to MRR RTSP.

## Scope and verification

Implements hello, complete roverState, drive, servo, headlight, cancellation stop and command ACKs. Unsupported commands return errors; unavailable sensors are null. No fabricated wheel speeds, battery, docking, audio or Linux management. Protocol: https://github.com/legop3/MultiRoombaRover/blob/main/docs/rover-protocol.md

CI builds firmware; hardware verification is pending. Test neutral, direction, tilt clearance, headlight, commands, disconnect, stale-drive stop, reconnect and video relay before operation. Not a hardware-certified release.
