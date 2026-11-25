NS      ?= auction
CLUSTER ?= auction
IMAGE   ?= bidder:dev

.PHONY: build up down logs status

build:   ## Build the image and load it into the k3d cluster
	docker build -t $(IMAGE) .
	k3d image import $(IMAGE) -c $(CLUSTER)

up: build   ## Deploy every bidder in bidders.yaml
	helm upgrade --install bidders ./chart -n $(NS) -f bidders.yaml
	kubectl -n $(NS) rollout restart deploy -l app=bidder

down:   ## Remove all bidders
	helm uninstall bidders -n $(NS)

status:
	kubectl -n $(NS) get pods -l app=bidder -o wide

logs:   ## make logs B=alice
	@test -n "$(B)" || { echo "usage: make logs B=alice"; exit 1; }
	kubectl -n $(NS) logs -f deploy/bidder-$(B)