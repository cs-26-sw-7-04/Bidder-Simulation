import requests
from dataclasses import dataclass

ah_url = 'http://localhost:7777'

@dataclass
class Outcome:
    @dataclass
    class Item:
        bidder_id: str
        task_ids: List[str]
        payment: int
    awards: List[Outcome.Item]
    unallocated: List[str]
    welfare: int

    def bidder_award(self, bidder_id): #there is a better way of doing this
        return list(filter(lambda award: award.bidder_id==bidder_id, self.awards))[0]
    
    @classmethod
    def from_json(cls, d):
        return cls([cls.Item(a['bidder_id'], 
                             a['task_ids'], 
                             a['payment']) 
                    for a in d['awards']], 
                   d['unallocated'], 
                   d[welfare])

class VickreyOperator:
    api_key = 'k-op'
    
    def __init__(self):
        self.auction_id = None

    def open_auction(self):
        res = requests.post(ah_url+"/operator/auctions/", headers={'X-API-Key': self.api_key}).json()
        self.auction_id=['auction_id']

    def clear_auction(self) -> Outcome:
        res = requests.get(f"{ah_url}/operator/auctions/{self.auction_id}/clear?force=true")
        return Outcome.from_json(res.json())


o = VickreyOperator()
o.open_auction()
outcome = o.clear_auction()
print(outcome)
