#!/usr/bin/env python3
"""Signal activity or manage automatic hibernation over a local Bloodboxer API socket."""
import argparse
import http.client
import json
from pathlib import Path
import socket
import sys

DEFAULT = Path(__file__).resolve().parents[1] / "examples/lifecycle.json"


def request(address, action, policy=None):
    route = "/lifecycle"
    data = {}
    if action == "enable":
        data = policy
    elif action == "disable":
        data = {"enabled": False}
    elif action != "status":
        route += "/" + action
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(120)
        sock.connect(address)
        conn = http.client.HTTPConnection("localhost")
        conn.sock = sock
        if action == "status":
            conn.request("GET", route)
        else:
            conn.request("PUT", route, json.dumps(data), {"Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read()
        if response.status not in (200, 204):
            raise RuntimeError(f"{route} returned {response.status} {body.decode(errors='replace')}")
        return json.loads(body) if body else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True, help="Bloodboxer Unix API socket")
    actions = parser.add_subparsers(dest="action", required=True)
    enable = actions.add_parser("enable", help="configure a private snapshot directory and idle timers")
    enable.add_argument("directory", type=Path)
    enable.add_argument("--policy", type=Path, default=DEFAULT, help="JSON policy, directory overridden")
    for action in ("disable", "activity", "hibernate", "wake", "status"):
        actions.add_parser(action)
    args = parser.parse_args()
    policy = None
    if args.action == "enable":
        policy = json.loads(args.policy.read_text())
        if not isinstance(policy, dict) or policy.get("enabled") is not True:
            parser.error("supply an enabled lifecycle policy")
        args.directory.mkdir(mode=0o700, exist_ok=True)
        policy["directory"] = str(args.directory.absolute())
    result = request(args.socket, args.action, policy)
    if result is not None:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
        sys.exit(str(error))
