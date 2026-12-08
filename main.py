"""Punkt wejścia aplikacji Monitor i analizator energii fotowoltaicznej."""

from __future__ import annotations

import argparse
import sys

from gui import launch_app
from energy_logger import run_logger
from sample_data_generator import generate_sample_dataset


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor i analizator bilansu energii fotowoltaicznej")
    parser.add_argument("--gui", action="store_true", default=True, help="Uruchom aplikację graficzną PyQt6")
    parser.add_argument("--log", action="store_true", help="Uruchom rejestrator energii w trybie konsolowym")
    parser.add_argument("--generate-sample", action="store_true", help="Wygeneruj syntetyczną historię 14 dni")
    parser.add_argument("--host", default="http://192.168.0.48", help="Adres IP licznika")
    parser.add_argument("--interval", type=float, default=10.0, help="Interwał próbkowania (s)")
    parser.add_argument("--output", default="energy_log.csv", help="Ścieżka pliku wyjściowego")

    args, remaining = parser.parse_known_args()

    if args.log:
        run_logger(base_url=args.host, interval=args.interval, output_file=args.output)
    elif args.generate_sample:
        generate_sample_dataset(days=14, step_minutes=15, output_file="sample_history.csv")
    else:
        launch_app()


if __name__ == "__main__":
    main()
