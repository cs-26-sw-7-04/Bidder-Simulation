import argparse
import os
import sys
from datetime import timedelta

import data_simulator
import simple_simulator
from bidder.auction import HttpAuctionHouse
from bidder.config import Hardware, Strategy, Tariff
from bidder.config_file import yaml_to_flags
from bidder.timeseries import parse_utc

DATASETS = ["aau", "mexico"]  # The ones with 1-minute power data. rye only has hourly data


def main(argv: list[str] | None = None) -> int:
    print("Hello from bidder-simulation!")
    ap = argparse.ArgumentParser(description="Bidder Simulation")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ap_run_simple = sub.add_parser("run-simple", help="Run the bidder simulation with a preset")
    ap_run_simple.add_argument("--power-generation", type=int, default=10, help="What power generation is currently active (Wh)")
    ap_run_simple.add_argument("--power-consumption", type=int, default=10, help="What power consumption is currently active (Wh)")
    ap_run_simple.add_argument("--compute", type=int, default=1, help="What compute power should be used? (to be determined what unit)")
    ap_run_simple.add_argument("--compute-consumption", type=int, default=1, help="What compute consumption is currently active (Wh)")
    ap_run_simple.add_argument("--auction-ip", type=str, default="localhost:8080", help="Which IP address the auction server is running on")
    ap_run_simple.add_argument("--grid-price", type=float, default=1.0, help="Price per Wh")
    ap_run_simple.add_argument("--api-key", type=str, default=os.environ.get("AH_API_KEY", "k-bob"), help="Bidder API key")

    ap_run_data = sub.add_parser("run-data", help="Run the bidder simulation with a dataset")
    ap_run_data.add_argument("--config", type=str, default=None, help="YAML file with any of the settings below (flags given here override it)")
    ap_run_data.add_argument("--dataset", type=str, choices=DATASETS, default=os.environ.get("BIDDER_DATASET", "mexico"), help="Which dataset to use for the simulation (env BIDDER_DATASET sets the default)")
    ap_run_data.add_argument("--auction-ip", type=str, default="localhost:8080", help="host:port of the auction house (a leading http:// is accepted and removed)")
    ap_run_data.add_argument("--speed", type=float, default=1, help="Simulated seconds per real second (mock house only; the real house runs on wall-clock time)")
    ap_run_data.add_argument("--start-time", type=str, default=None, help="Which time to start the simulation at, in UTC format (YYYY-MM-DDTHH:MM:SSZ)")
    ap_run_data.add_argument("--compute-power", type=float, default=472, help="What compute power should be used? (GFLOPS) (62 for a Raspberry Pi 3, 472 for a Jetson Nano)")
    ap_run_data.add_argument("--compute-max-power", type=float, default=10, help="What is the power consumption of max usage of compute power? (W)")
    ap_run_data.add_argument("--compute-idle-power", type=float, default=2, help="Power consumption when idle (W), spent whether or not a task runs")
    ap_run_data.add_argument("--compute-efficiency", type=float, default=0.5, help="Share of peak FLOPS a real task achieves")
    ap_run_data.add_argument("--grid-import-price", type=float, default=0.30, help="Price per kWh taken from the grid")
    ap_run_data.add_argument("--grid-export-price", type=float, default=0.08, help="Price per kWh fed into the grid (the value of using surplus yourself)")
    ap_run_data.add_argument("--price-unit", type=float, default=1e-6, help="Currency per unit of the auction's integer prices")
    ap_run_data.add_argument("--forecast-uncertainty", type=float, default=0.1, help="Relative error of forecast generation per hour of lead")
    ap_run_data.add_argument("--bid-markup", type=float, default=0, help="Markup on the true cost (0 = truthful, the dominant strategy under VCG)")
    ap_run_data.add_argument("--max-bundle-size", type=int, default=3, help="Largest task combination to bid on")
    ap_run_data.add_argument("--horizon-hours", type=float, default=12, help="Hours of forecast to bid against")
    ap_run_data.add_argument("--tick-seconds", type=float, default=60, help="Simulated seconds per step (the data is 1-minute). Use a short tick, e.g. 5, with the real house")
    ap_run_data.add_argument("--warmup-hours", type=float, default=168, help="Hours of history to learn from before the default start")
    ap_run_data.add_argument("--max-steps", type=int, default=None, help="Stop after this many steps")
    ap_run_data.add_argument("--auction", choices=["mock", "http"], default="http", help="Only http is available at the moment")
    ap_run_data.add_argument("--api-key", type=str, default=os.environ.get("AH_API_KEY"), help="API key for the auction house (header set by env AH_AUTH_HEADER, default X-API-Key)")
    ap_run_data.add_argument("--auction-ip", "--auction-url", dest="auction_ip", type=str, default="localhost:7777",
                             help="host:port of the auction house (a leading http:// is accepted and removed)")
    # Not used while there is no mock house. Kept so existing config files still parse
    ap_run_data.add_argument("--bundle-interval-min", type=float, default=15, help="Simulated minutes between mock auctions")
    ap_run_data.add_argument("--seed", type=int, default=0, help="Seed for the mock auctions")

    ap_prepare = sub.add_parser("prepare-data", help="Convert the datasets to the common format, with actual + forecast weather")
    ap_prepare.add_argument("--site", choices=["aau", "rye", "mexico", "all"], default="all", help="Which dataset to prepare")
    ap_prepare.add_argument("--skip-forecast", action="store_true", help="Skip fetching weather forecasts (the Mexico HRRR download is large)")
    ap_prepare.add_argument("--fc-availability-lag-h", type=float, default=0, help="Extra hours a forecast run needs before it counts as available")

    argv = sys.argv[1:] if argv is None else argv
    args = ap.parse_args(argv)
    if args.cmd == "run-data" and args.config:
        # Insert the config's flags before the user's own, so the ones typed on the command line win
        i = argv.index("run-data") + 1
        args = ap.parse_args(argv[:i] + yaml_to_flags(args.config) + argv[i:])

    if args.cmd == "run-data":
        if args.auction != "http":
            ap.error("The mock auction house is not available, use --auction http")
        host = args.auction_ip.removeprefix("http://").rstrip("/")
        print(f"Running data simulation with dataset: {args.dataset}, auction house: {host}, tick: {args.tick_seconds}s")
        start_time = parse_utc(args.start_time) if args.start_time else None
        hw = Hardware(args.compute_power, args.compute_efficiency, args.compute_max_power, args.compute_idle_power)
        tariff = Tariff(args.grid_import_price, args.grid_export_price, args.price_unit)
        strategy = Strategy(args.forecast_uncertainty, args.bid_markup, args.max_bundle_size)
        house = HttpAuctionHouse(host, args.api_key)
        data_simulator.data_simulator_start(args.dataset, house, args.speed, start_time, hw, tariff, strategy,
                                            args.tick_seconds, args.warmup_hours, args.max_steps,
                                            args.horizon_hours)
        return 0

    if args.cmd == "run-simple":
        print(f"Running simple simulation with power generation: {args.power_generation}, power consumption: {args.power_consumption}, compute: {args.compute}, compute consumption: {args.compute_consumption}, auction IP: {args.auction_ip}, grid price: {args.grid_price}")
        simple_simulator.simple_simulator_start(args.power_generation, args.power_consumption, args.compute, args.auction_ip, args.compute_consumption, args.grid_price, args.api_key)
        return 0

    if args.cmd == "prepare-data":
        from bidder_data import build_site
        for site in ["aau", "rye", "mexico"] if args.site == "all" else [args.site]:
            build_site(site, skip_forecast=args.skip_forecast, lag_h=args.fc_availability_lag_h)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())