IMAGE ?= bidder
TAG   ?= 1.0
ONLY  ?=

.PHONY: build up down status

build:               ## Build the bidder image
	docker build -t $(IMAGE):$(TAG) .

up: build            ## Create a cluster for every bidder in bidders.yaml
	uv run --with pyyaml scripts/bidders.py up $(ONLY)

down:                ## Delete all bidder clusters
	uv run --with pyyaml scripts/bidders.py down $(ONLY)

status:              ## Show the pods of every bidder cluster
	uv run --with pyyaml scripts/bidders.py status $(ONLY)