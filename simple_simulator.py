def simple_simulator_start(power_generation: int, power_consumption: int, compute: int, auction_ip: str, compute_consumption: int, grid_price: float) -> None:
    print("Running simple simulation...")

    while True:
        # States:
        # No computation running, poll auction house for current bundle
        print("Polling auction house for current bundle...")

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
