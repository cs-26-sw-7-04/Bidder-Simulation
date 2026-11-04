import json
import subprocess
import sys

import yaml


def run(cmd, stdin=None, check=True):
    return subprocess.run(cmd, input=stdin, text=True, check=check)


def existing_clusters():
    out = subprocess.run(["k3d", "cluster", "list", "-o", "json"],
                         capture_output=True, text=True, check=True).stdout
    return {c["name"] for c in json.loads(out)}


def load():
    with open("bidders.yaml") as f:
        cfg = yaml.safe_load(f)
    d = cfg["defaults"]
    bidders = []
    for b in cfg["bidders"]:
        env = {**d.get("env", {}), **b.get("env", {}), "BIDDER_ID": b["name"]}
        bidders.append({
            "name": b["name"],
            "cluster": f"bidder-{b['name']}",
            "image": b.get("image", d["image"]),
            "network": d["network"],
            "replicas": b.get("replicas", d.get("replicas", 1)),
            "resources": b.get("resources", d["resources"]),
            "env": {k: str(v) for k, v in env.items()},  # env values must be strings
        })
    return bidders


def manifest(b):
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "bidder"},
        "spec": {
            "replicas": b["replicas"],
            "selector": {"matchLabels": {"app": "bidder"}},
            "template": {
                "metadata": {"labels": {"app": "bidder"}},
                "spec": {"containers": [{
                    "name": "bidder",
                    "image": b["image"],
                    "imagePullPolicy": "IfNotPresent",
                    "env": [{"name": k, "value": v} for k, v in b["env"].items()],
                    "resources": b["resources"],
                }]},
            },
        },
    }


def up(b):
    ctx = f"k3d-{b['cluster']}"
    if b["cluster"] not in existing_clusters():
        run(["k3d", "cluster", "create", b["cluster"],
             "--servers", "1", "--agents", "0", "--network", b["network"]])
    run(["k3d", "image", "import", b["image"], "-c", b["cluster"]])
    run(["kubectl", "--context", ctx, "apply", "-f", "-"],
        stdin=yaml.safe_dump(manifest(b)))
    run(["kubectl", "--context", ctx, "rollout", "restart", "deployment/bidder"])
    run(["kubectl", "--context", ctx, "rollout", "status",
         "deployment/bidder", "--timeout=120s"])


def down(b):
    if b["cluster"] in existing_clusters():
        run(["k3d", "cluster", "delete", b["cluster"]])


def status(b):
    print(f"--- {b['name']} ---")
    run(["kubectl", "--context", f"k3d-{b['cluster']}", "get", "pods"], check=False)


if __name__ == "__main__":
    action, only = sys.argv[1], sys.argv[2:]
    actions = {"up": up, "down": down, "status": status}
    for b in load():
        if only and b["name"] not in only:
            continue
        actions[action](b)


