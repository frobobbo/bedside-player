#!/usr/bin/env python3
"""Blink the Bedside Player status LED three times."""

import os
from time import sleep

from gpiozero import LED
from gpiozero.exc import GPIOZeroError


def main():
    os.environ.setdefault("GPIOZERO_PIN_FACTORY", "lgpio")
    try:
        with LED(23, initial_value=False) as led:
            print("Watch the LED on BCM GPIO 23 (physical pin 16).", flush=True)
            for blink in range(1, 4):
                print(f"Blink {blink}: on", flush=True)
                led.on()
                sleep(1)
                led.off()
                sleep(1)
            print("Done. Expected result: three blinks, then off.")
    except (GPIOZeroError, OSError, RuntimeError) as error:
        print(f"Could not test GPIO 23: {error}")
        print("Run as the Bedside Player user and stop the service if it owns the pin.")
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
