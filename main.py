from __future__ import annotations
import argparse
from pathlib import Path

def main(argv: list[str] | None = None) -> int:
    print("Hello from bidder-simulation!")
    ap = argparse.ArgumentParser(description="Bidder Simulation")
    sub = ap.add_subparsers()

    ap_run = sub.add_parser("run", help="Run the bidder simulation")
    ap_run.add_argument("--datatype", type=str, default="Norway", help="Which dataset to use for the simulation")
    ap_run.add_argument("--speed", type=int, default=1, help="Which speed the bidders go through the dataset")

    ap_run_simple = sub.add_parser("run-simple", help="Run the bidder simulation with a preset")
    ap_run_simple.add_argument("--power-generation", type=int, default=10, help="What power generation is currently active (mWh)")
    ap_run_simple.add_argument("--power-consumption", type=int, default=10, help="What power consumption is currently active (mWh)")
    ap_run_simple.add_argument("--compute", type=int, default=1, help="What compute power should be used? (to be determined what unit)")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        print(f"Running simulation with datatype: {args.datatype} and speed: {args.speed}")
        # Here you would add the code to actually run the simulation
        return 0

    if args.cmd == "run-simple":
        print(f"Running simple simulation with power generation: {args.power_generation}, power consumption: {args.power_consumption}, compute: {args.compute}")
        # Here you would add the code to actually run the simple simulation
        return 0


    # How did you get here dude?
    print("No command provided. Use 'run' or 'run-simple'.")
    return 1

if __name__ == "__main__":
    main()
