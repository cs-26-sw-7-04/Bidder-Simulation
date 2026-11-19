import requests
import json
from datetime import datetime,timedelta
import pprint
pp = pprint.PrettyPrinter(indent=4).pprint

API_KEY = 'k-sub'
OP_API_KEY = 'k-op'

resp = requests.post("http://localhost:7777/tasks", headers={"X-API-Key": API_KEY}, json={
    "image": "foobarbaz I think this is a url",
    "deadline": (datetime.now() + timedelta(seconds=3)).isoformat(),
    "max_budget": 1000})

print(pp(resp.json()))

resp = requests.post("http://localhost:7777/operator/auctions", headers={"X-API-Key": OP_API_KEY})

resp = requests.post("http://localhost:7777/tasks", headers={"X-API-Key": API_KEY}, json={
    "image": "foobarbaz I think this is a url",
    "deadline": (datetime.now() + timedelta(seconds=3)).isoformat(),
    "max_budget": 1000})

print("Current tasks:")

resp = requests.get("http://localhost:7777/auctions", headers={"X-API-Key": API_KEY})
print(pp(resp.json()))
