# Install

```bash
uv sync
```


> readme is proably out of date

# Run a simple bidder

```bash
uv run main.py simple --generation=100 --consumption=10 --api-key=alice-key
```

# Run a data bidder

```bash
uv run main.py data --dataset=data/processed/aau_power_1min.parquet --speed=60 --api-key=carol-key
```

# Build the image

```bash
docker build -t bidder:dev .
```

# Run the image locally

```bash
docker run --rm --network host bidder:dev simple --auction-url=http://localhost:7777 --api-key=alice-key
```

# Import the image into the cluster

```bash
k3d image import bidder:dev -c auction
```

# Deploy all bidders to the cluster

```bash
make up
```

# Show bidder pods

```bash
make status
```

# Follow a bidder's log

```bash
make logs B=alice
```

# Remove all bidders

```bash
make down
```