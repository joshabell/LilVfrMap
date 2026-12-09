# SPDX-FileCopyrightText: 2022 Joshua Abell
#
# SPDX-License-Identifier: BSD-3-Clause
#

"""Little VFR/IFR Map

Lights a NeoPixel per airport in the color of its current flight category,
using METARs from CheckWX (https://www.checkwxapi.com/).

Built to run unattended for months:
  * all stations are fetched in a single HTTPS request
  * network errors are retried with backoff instead of crashing
  * a hardware watchdog resets the board if anything hangs
  * the board reboots itself every few hours ("reboot_hours" in stations.json)
  * if no update succeeds for a while, the LEDs go dark and the board reboots
"""

import json
import os
import time
import traceback

import adafruit_connection_manager
import adafruit_requests
import board
import microcontroller
import neopixel
import supervisor
import wifi
from watchdog import WatchDogMode

# --- Tuning -----------------------------------------------------------------

PIXEL_PIN = board.IO16
BRIGHTNESS = 0.1
WATCHDOG_TIMEOUT = 60  # seconds without a feed before a hardware reset
HTTP_TIMEOUT = 20  # seconds for a single socket operation
WIFI_TIMEOUT = 20  # seconds to wait for a WiFi connection
RETRY_DELAYS = (30, 60, 120, 300)  # seconds between attempts after a failure
GIVE_UP_AFTER = 30 * 60  # seconds without a good update before blanking + reboot

WHITE = (255, 255, 255)
OFF = (0, 0, 0)
CATEGORY_COLORS = {
    "VFR": 0x00FF00,  # green
    "MVFR": 0x0000FF,  # blue
    "IFR": 0xFF0000,  # red
    "LIFR": 0xFF00FF,  # magenta
    "UNK": 0x000000,  # off
}


def log(*args):
    print("[%7d]" % time.monotonic(), *args)


# --- Configuration ----------------------------------------------------------

with open("stations.json") as f:
    config = json.load(f)

stations = config["list"]
refresh_seconds = config.get("refresh_rate", 10) * 60
reboot_seconds = config.get("reboot_hours", 6) * 3600  # 0 disables
favorite = None
for station in stations:
    if station.get("favorite"):
        favorite = station

ssid = os.getenv("CIRCUITPY_WIFI_SSID")
password = os.getenv("CIRCUITPY_WIFI_PASSWORD")
api_key = os.getenv("CHECKWX_API_KEY")

num_pixels = max(s["led"] for s in stations) + 1
pixels = neopixel.NeoPixel(PIXEL_PIN, num_pixels, brightness=BRIGHTNESS, auto_write=False)

# Flash white only on a real power-up or reset-button press. After our own
# scheduled reboots (or a watchdog reset) the LEDs still hold the last colors,
# so leave them alone and the map doesn't blink.
if microcontroller.cpu.reset_reason in (
    microcontroller.ResetReason.POWER_ON,
    microcontroller.ResetReason.RESET_PIN,
):
    pixels.fill(WHITE)
    pixels.show()

if not (ssid and password and api_key):
    print("Missing settings! Add these to settings.toml on the CIRCUITPY drive:")
    print('  CIRCUITPY_WIFI_SSID = "your network"')
    print('  CIRCUITPY_WIFI_PASSWORD = "your password"')
    print('  CHECKWX_API_KEY = "key from https://www.checkwxapi.com/"')
    while True:
        time.sleep(60)

# --- Watchdog ---------------------------------------------------------------

wdt = microcontroller.watchdog
wdt.timeout = WATCHDOG_TIMEOUT
wdt.mode = WatchDogMode.RESET


def sleep(seconds):
    """Sleep while keeping the watchdog fed and blinking the favorite."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        wdt.feed()
        if favorite is not None:
            led = favorite["led"]
            color = pixels[led]
            pixels[led] = OFF
            pixels.show()
            time.sleep(0.2)
            pixels[led] = color
            pixels.show()
        time.sleep(1)


def reboot(reason):
    log("Rebooting:", reason)
    time.sleep(1)  # let the message reach the serial console
    microcontroller.reset()


# --- Networking -------------------------------------------------------------

pool = adafruit_connection_manager.get_radio_socketpool(wifi.radio)
ssl_context = adafruit_connection_manager.get_radio_ssl_context(wifi.radio)
requests = adafruit_requests.Session(pool, ssl_context)

url = "https://api.checkwx.com/metar/%s/decoded" % ",".join(s["icao"] for s in stations)
headers = {"X-API-Key": api_key}


def ensure_wifi():
    if wifi.radio.connected and wifi.radio.ipv4_address:
        return
    log("Connecting to WiFi", ssid)
    wdt.feed()
    wifi.radio.connect(ssid, password, timeout=WIFI_TIMEOUT)
    wdt.feed()
    log("Connected, IP", wifi.radio.ipv4_address)


def fetch_categories():
    """Return {icao: flight_category} for every station CheckWX reported."""
    ensure_wifi()
    log("Fetching", url)
    wdt.feed()
    with requests.get(url, headers=headers, timeout=HTTP_TIMEOUT) as response:
        wdt.feed()
        if response.status_code != 200:
            raise RuntimeError("HTTP %d: %s" % (response.status_code, response.text[:200]))
        data = response.json()
    wdt.feed()
    categories = {}
    for metar in data.get("data", []):
        # Stations CheckWX doesn't know come back as plain strings.
        if isinstance(metar, dict) and "icao" in metar:
            categories[metar["icao"]] = metar.get("flight_category") or "UNK"
    return categories


def show(categories):
    for station in stations:
        category = categories.get(station["icao"], "UNK")
        pixels[station["led"]] = CATEGORY_COLORS.get(category, CATEGORY_COLORS["UNK"])
        log("  %s %s" % (station["icao"], category))
    pixels.show()


def close_sockets():
    try:
        adafruit_connection_manager.connection_manager_close_all(pool)
    except Exception as e:  # pylint: disable=broad-except
        log("Closing sockets failed:", e)


# --- Main loop --------------------------------------------------------------


def main():
    log("Lil' VFR Map starting;", len(stations), "stations, reset reason",
        microcontroller.cpu.reset_reason)
    last_success = time.monotonic()
    failures = 0
    while True:
        try:
            show(fetch_categories())
            last_success = time.monotonic()
            failures = 0
            delay = refresh_seconds
        except Exception as e:  # pylint: disable=broad-except
            failures += 1
            log("Update failed (%d in a row):" % failures, repr(e))
            close_sockets()
            if time.monotonic() - last_success > GIVE_UP_AFTER:
                # Don't keep showing old weather as if it were current.
                pixels.fill(OFF)
                pixels.show()
                reboot("no successful update for %d minutes" % (GIVE_UP_AFTER // 60))
            delay = min(RETRY_DELAYS[min(failures, len(RETRY_DELAYS)) - 1], refresh_seconds)

        if reboot_seconds and time.monotonic() + delay > reboot_seconds:
            reboot("scheduled reboot after %d hours" % (reboot_seconds // 3600))
        sleep(delay)


try:
    main()
except KeyboardInterrupt:
    # Ctrl-C from the serial console: stop the watchdog and drop to the REPL.
    wdt.mode = None
    raise
except Exception as e:  # pylint: disable=broad-except
    traceback.print_exception(e)
    reboot("unexpected error")
