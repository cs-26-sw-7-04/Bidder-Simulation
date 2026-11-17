import argparse
import os

import simulator


def main(argv: list[str] | None = None) -> int:
    """:3"""
    ap = argparse.ArgumentParser(description="Bidder simulation")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--auction-url", default="http://localhost:7777")
        p.add_argument("--api-key", default=os.environ.get("AH_API_KEY"))
        p.add_argument("--compute", type=int, default=1)
        p.add_argument("--grid-price", type=float, default=1.0, help="Price per Wh from the grid")
        p.add_argument("--margin", type=float, default=0.0, help="Fraction added to cost")
        p.add_argument(
            "--report-results",
            action="store_true",
            help="Report assignments immediately instead of waiting for the task container",
        )

    simple = sub.add_parser("simple", help="Bid with a fixed energy state")
    common(simple)
    simple.add_argument("--generation", type=float, default=10, help="Power generation (W)")
    simple.add_argument("--consumption", type=float, default=10, help="Power consumption (W)")

    data = sub.add_parser("data", help="Bid with the energy state replayed from a dataset")
    common(data)
    data.add_argument("--dataset", required=True, help="Path to a processed parquet file")
    data.add_argument("--start", default=None, help="Simulated start time, ISO 8601")
    data.add_argument("--speed", type=float, default=60.0, help="Simulated seconds per real second")

    prep = sub.add_parser("prepare-data", help="Convert the datasets to the common format")
    prep.add_argument("--site", choices=["aau", "rye", "mexico", "all"], default="all")
    prep.add_argument("--skip-forecast", action="store_true")
    prep.add_argument("--fc-availability-lag-h", type=float, default=0)

    args = ap.parse_args(argv)

    if args.cmd == "prepare-data":
        from bidder_data import build_site
        for site in ["aau", "rye", "mexico"] if args.site == "all" else [args.site]:
            build_site(site, skip_forecast=args.skip_forecast, lag_h=args.fc_availability_lag_h)
        return 0

    if args.cmd == "simple":
        source = simulator.ConstantState(simulator.State(
            args.generation, args.consumption, args.compute, args.grid_price))
    else:
        source = simulator.DatasetState(
            args.dataset, args.start, args.speed, args.compute, args.grid_price)
    simulator.run(source, args.auction_url, args.api_key, args.margin, args.report_results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
