#!/usr/bin/env python3
"""Test the Bedside Player arcade switch on BCM GPIO 17."""

import os
from signal import pause

from gpiozero import Button
from gpiozero.exc import GPIOZeroError

from player import BUTTON_DEBOUNCE_SECONDS


def main():
    os.environ.setdefault("GPIOZERO_PIN_FACTORY", "lgpio")
    try:
        with Button(17, pull_up=True, bounce_time=BUTTON_DEBOUNCE_SECONDS) as button:
            button.when_pressed = lambda: print("Pressed", flush=True)
            button.when_released = lambda: print("Released", flush=True)
            print("Testing BCM GPIO 17 (physical pin 11). Press Ctrl+C to exit.", flush=True)
            initial = "pressed" if button.is_pressed else "released"
            print(f"Initial state: {initial}", flush=True)
            while True:
                pause()
    except KeyboardInterrupt:
        print("\nButton test stopped.")
        return 0
    except (GPIOZeroError, OSError, RuntimeError) as error:
        print(f"Could not test GPIO 17: {error}")
        print("Run as the Bedside Player user and stop the service if it owns the pin.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
