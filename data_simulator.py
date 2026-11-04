import csv
from datetime import datetime, timedelta, timezone

TIMESTAMP_COLUMN = "timestamp_utc"


def parse_utc(value: str) -> datetime:
    # Parses ISO 8601 timestamps such as 2022-05-01T07:00:00Z; naive values are assumed to be UTC
    ts = datetime.fromisoformat(value)
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)


def _convert(row: dict) -> dict:
    # Timestamps become datetimes, empty cells None, and numeric cells floats
    data = {}
    for column, value in row.items():
        if column == TIMESTAMP_COLUMN:
            data[column] = parse_utc(value)
        elif value == "":
            data[column] = None
        else:
            try:
                data[column] = float(value)
            except ValueError:
                data[column] = value
    return data


class CsvTimeSeries:
    """Streams a time-sorted CSV row by row, so the file is never loaded into memory.

    Simulation time only moves forward, so this is a forward-only cursor holding three rows:
    the last row at or before the previous lookup time, the row after it, and the one after that.
    """

    def __init__(self, path: str):
        self.path = path
        self._open()

    def _open(self) -> None:
        self.file = open(self.path, newline="")
        self.rows = map(_convert, csv.DictReader(self.file))
        self.prev = None
        self.next = next(self.rows, None)
        self.after = next(self.rows, None)

    def close(self) -> None:
        self.file.close()

    def first_timestamp(self) -> datetime:
        with open(self.path, newline="") as f:
            return parse_utc(next(csv.DictReader(f))[TIMESTAMP_COLUMN])

    def row_after_closest(self, t: datetime) -> dict | None:
        """Finds the row closest to t and returns the row after it."""
        if self.prev is not None and t < self.prev[TIMESTAMP_COLUMN]:
            # Time went backwards, so start over from the top of the file
            self.close()
            self._open()
        while self.next is not None and self.next[TIMESTAMP_COLUMN] <= t:
            self.prev, self.next, self.after = self.next, self.after, next(self.rows, None)

        if self.next is None:
            return None  # t is past the end of the dataset
        if self.prev is not None and t - self.prev[TIMESTAMP_COLUMN] <= self.next[TIMESTAMP_COLUMN] - t:
            return self.next
        return self.after


def data_simulator_start(dataset: str, auction_ip: str, simulation_speed: float, simulation_start_point: datetime | None, compute_power: int, compute_max_power: int) -> None:
    print("Running data simulation...")

    csv_file = f"data/processed/{dataset}_power_1min.csv"
    series = CsvTimeSeries(csv_file)

    if simulation_start_point:
        internal_time = simulation_start_point
    else:
        #Grab time from first row of the dataset
        internal_time = series.first_timestamp()

    while True:
        # Time should be updated based on the simulation speed and the time elapsed since the last iteration
        internal_time += timedelta(seconds=1 * simulation_speed)

        print(f"Current simulation time: {internal_time}")
        # States:
        # No computation running, poll auction house for current bundle
        print("Polling auction house for current bundle...")
        data_object = get_current_data(internal_time, dataset, series)


        # Get auctions that havent been bid on previsouly
        set_of_prev_auctions = set()
        current_bundle = get_current_bundle(auction_ip)
        for task in current_bundle:
            set_of_prev_auctions.add(task["task_id"])
        # Filter out auctions that have already been bid on
        current_bundle = [task for task in current_bundle if task["task_id"] not in set_of_prev_auctions]

        #This is a really really shit way to do this, and complexity rises over time, maybe if task ID's are only increasing linearly, just track largest bid on yet
        # to be placed

        # Compute different bid combinations that would be profitable given the current bundle and the power generation/consumption
        print(f"Current bundle: {current_bundle}")
        bids = []
        for task in current_bundle:
            task_id = task["task_id"]
            max_price = task["max_price"]
            task_flops = task["flops"]
            power_generation = data_object["power_generation"]
            power_consumption = data_object["power_consumption"]
            compute_consumption = data_object["compute_consumption"]
            grid_price = data_object["grid_price"]
            compute = data_object["compute"]

            # Calculate the cost of running this task based on power consumption and compute consumption
            power_surplus = power_generation - power_consumption - compute_consumption

            estimated_grid_cost = 0

            if (power_surplus <= 0):
                estimated_grid_cost = grid_price * (task_flops / compute) * (-power_surplus)
            else:
                estimated_grid_cost = 0

            if estimated_grid_cost < max_price:
                bid_price = max_price - estimated_grid_cost
                bids.append({"task_id": task_id, "bid_price": bid_price})
                print(f"Calculated bid for task {task_id}: {bid_price}")
            else:
                print(f"Task {task_id} is not profitable to bid on.")
        # Submit bids to auction house using API call
        submit_bids(auction_ip, bids)

        # Wait for auction house to respond with results of the auction
        auction_results = wait_for_auction_results(auction_ip)

        # Process the auction results
        print(f"Auction results: {auction_results}")



def get_current_bundle(auction_ip: str) -> dict:
    # Placeholder for API call to auction house to get current bundle
    print(f"Getting current bundle from auction house at {auction_ip}...")
    # List of tasks with their respective prices and quantities + additional information about the auction
    # Inference on a small YOLO11S model on an image set with 3000 images, using 640x640 pictures, with 24 classes
    # This was evaluated on 2 RTX 4090's
    # 1 second was spent on inference, with a GFLOPS of 21.4
    # Meaning, it took 21.4 GFLOPS to process 3000 images, or 0.00713 GFLOPS per image
    # https://arxiv.org/html/2411.00201v1
    return [{"task_id": 1, "max_price": 10, "flops": 21400000000}, {"task_id": 2, "max_price": 20, "flops": 7800000000}]

def submit_bids(auction_ip: str, bids: list) -> None:
    # Placeholder for API call to auction house to submit bids
    print(f"Submitting bids to auction house at {auction_ip}...")
    for bid in bids:
        print(f"Submitting bid for task {bid['task_id']} with price {bid['bid_price']}")

def wait_for_auction_results(auction_ip: str) -> dict:
    # Placeholder for API call to auction house to wait for results
    print(f"Waiting for auction results from auction house at {auction_ip}...")
    # Simulate waiting for results
    import time
    time.sleep(2)
    # Return mock results
    return {"task_id": 1, "status": "won", "price": 8}



def get_current_data(internal_time: datetime, dataset: str, series: CsvTimeSeries) -> dict | None:
    # Placeholder for API call to get current data
    print(f"Getting current data for {internal_time} and dataset {dataset}...")

    # Data is found in data/processed/{dataset}_power_1min.csv, sorted by timestamp_utc
    # Simulation will use 1 min datasets

    # The series keeps a cursor into the file and reads forward from the last position
    return series.row_after_closest(internal_time)
