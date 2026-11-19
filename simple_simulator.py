import math
from datetime import datetime, timedelta, timezone
from uuid import UUID

import requests

from bidder.api import BidRequest, Resources, TaskOffer

PROTOCOL = "http://"

def simple_simulator_start(power_generation: int, power_consumption: int, compute: int, auction_ip: str, compute_consumption: int, grid_price: float, api_key: str) -> None:
    print("Running simple simulation...")

    while True:
        # States:
        # No computation running, poll auction house for current bundle
        print("Polling auction house for current bundle...")

        # Get auctions that havent been bid on previsouly
        set_of_prev_auctions = set()
        current_bundle = get_current_bundle(auction_ip, api_key)
        for task in current_bundle:
            set_of_prev_auctions.add(task.task_id)
        # Filter out auctions that have already been bid on
        current_bundle = [task for task in current_bundle if task.task_id not in set_of_prev_auctions]

        #This is a really really shit way to do this, and complexity rises over time, maybe if task ID's are only increasing linearly, just track largest bid on yet
        # to be placed

        # Compute different bid combinations that would be profitable given the current bundle and the power generation/consumption
        print(f"Current bundle: {current_bundle}")
        bids = []
        for task in current_bundle:
            task_flops = task.resources.flops

            # Calculate the cost of running this task based on power consumption and compute consumption
            power_surplus = power_generation - power_consumption - compute_consumption

            estimated_grid_cost = 0

            if (power_surplus <= 0):
                estimated_grid_cost = grid_price * (task_flops / compute) * (-power_surplus)
            else:
                estimated_grid_cost = 0

            # Offers don't show the buyer's budget, so ask the estimated cost and let the auction decide
            bid = BidRequest([task.task_id], math.ceil(estimated_grid_cost))
            bids.append(bid)
            print(f"Calculated bid for task {task.task_id}: {bid.price}")
        # Submit bids to auction house using API call
        submit_bids(auction_ip, api_key, bids)

        # Wait for auction house to respond with results of the auction
        auction_results = wait_for_auction_results(auction_ip, api_key)

        # Process the auction results
        print(f"Auction results: {auction_results}")



def get_current_bundle(auction_ip: str, api_key) -> list[TaskOffer]:
    # Placeholder for API call to auction house to get current bundle
    print(f"Getting current bundle from auction house at {auction_ip}...")
    # List of tasks with their respective prices and quantities + additional information about the auction
    # Inference on a small YOLO11S model on an image set with 3000 images, using 640x640 pictures, with 24 classes
    # This was evaluated on 2 RTX 4090's
    # 1 second was spent on inference, with a GFLOPS of 21.4
    # Meaning, it took 21.4 GFLOPS to process 3000 images, or 0.00713 GFLOPS per image
    # https://arxiv.org/html/2411.00201v1
    
    auctions_j = requests.get(f"{PROTOCOL}{auction_ip}/auctions", headers={'X-API-Key': api_key}).json()
    tasks = [TaskOffer.from_dict(task) for task in auctions_j[0]['tasks']]
    
    return tasks

def submit_bids(auction_ip: str, api_key, bids: list[BidRequest]) -> None:
    auctions_json = requests.get(f"{PROTOCOL}{auction_ip}/auctions").json()
    auction_id = auctions_json[0].get("auction_id")
    print(f"Submitting bids to auction house at {auction_ip}, ID {auction_id}")
    for bid in bids:
        print(f"Submitting bid {bid.to_dict()}")
        requests.put(f'{PROTOCOL}{auction_ip}/auctions/{auction_id}/bid', headers={'X-API-Key': api_key}, data=bid)

#TODO: We should probably have a way to distinguish "you get no tasks" from "brother wait a second I'm not done thinking"
def wait_for_auction_results(auction_ip: str, api_key) -> List[TaskOffer]:
    # Placeholder for API call to auction house to wait for results
    print(f"Waiting for auction results from auction house at {auction_ip}...")
    # Simulate waiting for results
    import time
    while True:
        time.sleep(1)
        assignments = requests.get(f'{PROTOCOL}{auction_ip}/assignments', headers={'X-API-Key': api_key}).json()
        print(f"Assignments: {assignments}")
        if assignments:
            return [TaskOffer.from_dict(t) for t in assignments]
