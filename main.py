from __future__ import annotations
import argparse
import simple_simulator
from pathlib import Path

def main(argv: list[str] | None = None) -> int:
    print("Hello from bidder-simulation!")
    ap = argparse.ArgumentParser(description="Bidder Simulation")
    sub = ap.add_subparsers(dest="cmd")

    ap_run = sub.add_parser("run", help="Run the bidder simulation")
    ap_run.add_argument("--datatype", type=str, default="Norway", help="Which dataset to use for the simulation")
    ap_run.add_argument("--speed", type=int, default=1, help="Which speed the bidders go through the dataset")
    ap_run.add_argument("--auction-ip", type=str, default="localhost:8080", help="Which IP address the auction server is running on")


    ap_run_simple = sub.add_parser("run-simple", help="Run the bidder simulation with a preset")
    ap_run_simple.add_argument("--power-generation", type=int, default=10, help="What power generation is currently active (Wh)")
    ap_run_simple.add_argument("--power-consumption", type=int, default=10, help="What power consumption is currently active (Wh)")
    ap_run_simple.add_argument("--compute", type=int, default=1, help="What compute power should be used? (to be determined what unit)")
    ap_run_simple.add_argument("--compute-consumption", type=int, default=1, help="What compute consumption is currently active (Wh)")
    ap_run_simple.add_argument("--auction-ip", type=str, default="localhost:8080", help="Which IP address the auction server is running on")

    ap_prepare = sub.add_parser("prepare-data", help="Convert the datasets to the common format, with actual + forecast weather")
    ap_prepare.add_argument("--site", choices=["aau", "rye", "mexico", "all"], default="all", help="Which dataset to prepare")
    ap_prepare.add_argument("--skip-forecast", action="store_true", help="Skip fetching weather forecasts (the Mexico HRRR download is large)")
    ap_prepare.add_argument("--fc-availability-lag-h", type=float, default=0, help="Extra hours a forecast run needs before it counts as available")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        print(f"Running simulation with datatype: {args.datatype} and speed: {args.speed}")
        print("Actually, this is not implemented yet, so nothing will happen.")
        return 0

    if args.cmd == "run-simple":
        print(f"Running simple simulation with power generation: {args.power_generation}, power consumption: {args.power_consumption}, compute: {args.compute}, compute consumption: {args.compute_consumption}, auction IP: {args.auction_ip}")
        simple_simulator.simple_simulator_start(args.power_generation, args.power_consumption, args.compute, args.auction_ip, args.compute_consumption, args.grid_price)
        return 0


    if args.cmd == "prepare-data":
        from bidder_data import build_site
        for site in ["aau", "rye", "mexico"] if args.site == "all" else [args.site]:
            build_site(site, skip_forecast=args.skip_forecast, lag_h=args.fc_availability_lag_h)
        return 0

    # How did you get here dude?
    print("No command provided. Use 'run', 'run-simple' or 'prepare-data'.")
    return 1

if __name__ == "__main__":
    main()
