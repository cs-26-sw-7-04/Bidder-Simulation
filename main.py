from __future__ import annotations
import argparse
import simple_simulator
import data_simulator
from pathlib import Path

def main(argv: list[str] | None = None) -> int:
    print("Hello from bidder-simulation!")
    ap = argparse.ArgumentParser(description="Bidder Simulation")
    sub = ap.add_subparsers(dest="cmd")

    ap_run_simple = sub.add_parser("run-simple", help="Run the bidder simulation with a preset")
    ap_run_simple.add_argument("--power-generation", type=int, default=10, help="What power generation is currently active (Wh)")
    ap_run_simple.add_argument("--power-consumption", type=int, default=10, help="What power consumption is currently active (Wh)")
    ap_run_simple.add_argument("--compute", type=int, default=1, help="What compute power should be used? (to be determined what unit)")
    ap_run_simple.add_argument("--compute-consumption", type=int, default=1, help="What compute consumption is currently active (Wh)")
    ap_run_simple.add_argument("--auction-ip", type=str, default="localhost:8080", help="Which IP address the auction server is running on")

    ap_run_data = sub.add_parser("run-data", help="Run the bidder simulation with a dataset")
    ap_run_data.add_argument("--dataset", type=str, default="mexico", help="Which dataset to use for the simulation, use aau or mexico")
    ap_run_data.add_argument("--auction-ip", type=str, default="localhost:8080", help="Which IP address the auction server is running on")
    ap_run_data.add_argument("--speed", type=float, default=1, help="Which speed the bidders go through the dataset")
    ap_run_data.add_argument("--start-time", type=str, default=None, help="Which time to start the simulation at, in UTC format (YYYY-MM-DDTHH:MM:SSZ)")
    ap_run_data.add_argument("--compute-power", type=int, default=1, help="What compute power should be used? (GFLOPS) (62 for a Raspberry Pi 3, 472 for a Jetson Nano)")
    ap_run_data.add_argument("--compute-max-power", type=int, default=1, help="What is the power consumption of max usage of compute power? (W)")


    ap_prepare = sub.add_parser("prepare-data", help="Convert the datasets to the common format, with actual + forecast weather")
    ap_prepare.add_argument("--site", choices=["aau", "rye", "mexico", "all"], default="all", help="Which dataset to prepare")
    ap_prepare.add_argument("--skip-forecast", action="store_true", help="Skip fetching weather forecasts (the Mexico HRRR download is large)")
    ap_prepare.add_argument("--fc-availability-lag-h", type=float, default=0, help="Extra hours a forecast run needs before it counts as available")
    args = ap.parse_args(argv)

    if args.cmd == "run-data":
        print(f"Running data simulation with dataset: {args.dataset}, auction IP: {args.auction_ip}, speed: {args.speed}")
        if args.start_time:
            start_time = data_simulator.parse_utc(args.start_time)
        else:
            start_time = None
        data_simulator.data_simulator_start(args.dataset, args.auction_ip, args.speed, start_time, args.compute_power, args.compute_max_power)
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
