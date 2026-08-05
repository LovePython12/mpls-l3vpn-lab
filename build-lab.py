#!/usr/bin/env python3
"""
Provision the MPLS L3VPN lab on EVE-NG via the REST API.

Rebuilds the entire topology from scratch: 9 c7200 nodes, 10 point-to-point
bridges, and per-node startup configs read from ./configs/.

    python3 build-lab.py --host 192.168.1.11 --user admin --password eve

Notes learned the hard way (see FINDINGS.md):
  * Networks created with visibility=0 are silently discarded on EVE-NG 5.0.1
    Community. Use visibility=1.
  * Writes to the same lab must be paced. Bursting requests corrupts the .unl
    and every endpoint then returns error 20003 (unparseable lab).
  * EVE injects a startup-config into NVRAM only on a node's FIRST start after
    config=1. A node that was already running will boot blank forever unless
    you wipe it. This script sets config=1 before any node is started.
"""

import argparse
import json
import pathlib
import sys
import time
import urllib.request

PACE = 0.6          # seconds between lab-mutating writes
IMAGE = "c7200-adventerprisek9-mz.152-4.M11.image"
IDLEPC = "0x62f21000"

# name -> (left, top) on the EVE canvas
NODES = [
    ("CE-A1",  50, 100), ("CE-B1",  50, 400),
    ("PE1",   230, 250), ("RR1",   420,  20),
    ("P1",    420, 150), ("P2",    420, 400),
    ("PE2",   620, 250),
    ("CE-A2", 800, 100), ("CE-B2", 800, 400),
]

# c7200 with PA-4E in slot 1: fa0/0=0, e1/0=16, e1/1=17, e1/2=18, e1/3=19
# (bridge name, nodeA, ifA, nodeB, ifB, left, top)
LINKS = [
    ("10.1.1.0/30",          "PE1", 17, "P1",   0, 330, 205),
    ("10.1.2.0/30",          "PE1", 18, "P2",   0, 330, 340),
    ("10.1.3.0/30",          "P1",  16, "P2",  16, 445, 285),
    ("10.1.4.0/30",          "P1",  17, "PE2", 17, 540, 205),
    ("10.1.5.0/30",          "P2",  17, "PE2", 18, 540, 340),
    ("10.1.6.0/30 RR",       "P1",  18, "RR1",  0, 445,  95),
    ("CUST-A 172.16.1.0/30", "PE1",  0, "CE-A1", 0, 150, 180),
    ("CUST-B 172.16.1.0/30", "PE1", 16, "CE-B1", 0, 150, 345),
    ("CUST-A 172.16.2.0/30", "PE2",  0, "CE-A2", 0, 720, 180),
    ("CUST-B 172.16.2.0/30", "PE2", 16, "CE-B2", 0, 720, 345),
]

# start order matters: core first, then PE/RR, then CE
WAVES = [["P1", "P2"], ["RR1", "PE1", "PE2"], ["CE-A1", "CE-B1", "CE-A2", "CE-B2"]]


class Eve:
    def __init__(self, host, user, password):
        self.base = f"http://{host}"
        self.cookie = None
        self._login(user, password)

    def _req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method)
        r.add_header("Content-Type", "application/json")
        if self.cookie:
            r.add_header("Cookie", self.cookie)
        with urllib.request.urlopen(r) as resp:
            if "Set-Cookie" in resp.headers:
                self.cookie = resp.headers["Set-Cookie"].split(";")[0]
            return json.loads(resp.read().decode())

    def _login(self, user, password):
        j = self._req("POST", "/api/auth/login",
                      {"username": user, "password": password, "html5": "-1"})
        if j.get("status") != "success":
            sys.exit(f"login failed: {j}")

    def get(self, p):          return self._req("GET", p)
    def post(self, p, b):      return self._req("POST", p, b)
    def put(self, p, b):       return self._req("PUT", p, b)
    def delete(self, p):       return self._req("DELETE", p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.1.11")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="eve")
    ap.add_argument("--name", default="MPLS-L3VPN")
    ap.add_argument("--start", action="store_true",
                    help="start nodes in waves after building")
    args = ap.parse_args()

    cfgdir = pathlib.Path(__file__).parent / "configs"
    if not cfgdir.is_dir():
        sys.exit("configs/ not found next to this script")

    eve = Eve(args.host, args.user, args.password)
    lab = f"/api/labs/{args.name}.unl"

    # ---- lab -------------------------------------------------------------
    try:
        eve.delete(lab)
        print(f"removed existing {args.name}.unl")
    except Exception:
        pass
    time.sleep(PACE)

    eve.post("/api/labs", {
        "path": "/", "name": args.name, "version": "1",
        "author": "Aymane El Ansari",
        "description": "MPLS L3VPN - AS65000 - two customers, identical address space",
    })
    eve.get(lab)                      # opening the lab binds it to the session
    print("lab created")

    # ---- nodes -----------------------------------------------------------
    ids = {}
    for name, left, top in NODES:
        j = eve.post(lab + "/nodes", {
            "type": "dynamips", "template": "c7200", "image": IMAGE,
            "name": name, "left": left, "top": top,
            "ram": 256, "nvram": 128, "idlepc": IDLEPC, "slot1": "PA-4E",
            "icon": "Router.png", "delay": 0, "config": "Unconfigured",
        })
        ids[name] = j["data"]["id"]
        print(f"  node {name} = {ids[name]}")
        time.sleep(PACE)

    # ---- links (bridge per p2p, then one interface PUT per node) ----------
    conn = {}
    for bname, a, ia, b, ib, left, top in LINKS:
        j = eve.post(lab + "/networks", {
            "count": 1, "visibility": "1", "name": bname,
            "type": "bridge", "left": left, "top": top,
        })
        net = j["data"]["id"]
        conn.setdefault(ids[a], {})[ia] = net
        conn.setdefault(ids[b], {})[ib] = net
        print(f"  bridge {bname} = {net}")
        time.sleep(PACE)

    for nid, ifaces in conn.items():
        eve.put(f"{lab}/nodes/{nid}/interfaces", ifaces)
        time.sleep(PACE)
    print("links wired")

    # ---- startup configs -------------------------------------------------
    for name, nid in ids.items():
        text = (cfgdir / f"{name}.txt").read_text()
        eve.put(f"{lab}/configs/{nid}", {"id": nid, "data": text})
        print(f"  config -> {name}")
        time.sleep(PACE)

    # enable them BEFORE any node is started (see module docstring)
    for name, nid in ids.items():
        n = eve.get(f"{lab}/nodes/{nid}")["data"]
        eve.put(f"{lab}/nodes/{nid}", {
            "id": nid, "name": n["name"], "type": n["type"],
            "template": n["template"], "image": n["image"],
            "left": n["left"], "top": n["top"], "ram": n["ram"],
            "nvram": n["nvram"], "idlepc": n["idlepc"], "slot1": n["slot1"],
            "icon": n["icon"], "delay": n["delay"], "config": 1,
        })
        time.sleep(PACE)
    print("startup-configs enabled")

    # ---- verify ----------------------------------------------------------
    topo = eve.get(lab + "/topology")["data"]
    members = {}
    for half in topo:
        members.setdefault(half["destination"], []).append(half["source"])
    bad = [n for n, m in members.items() if len(m) != 2]
    print(f"\n{len(ids)} nodes, {len(topo)} half-links, {len(members)} bridges")
    print("FAIL - bridge without exactly 2 members: " + str(bad) if bad
          else "OK - every bridge has exactly 2 members")

    # ---- optional start --------------------------------------------------
    if args.start:
        for i, wave in enumerate(WAVES, 1):
            print(f"\nwave {i}: {', '.join(wave)}")
            for name in wave:
                eve.get(f"{lab}/nodes/{ids[name]}/start")
                time.sleep(2)
            if i < len(WAVES):
                print("  waiting 90s for boot + protocol convergence...")
                time.sleep(90)
        print("\nall nodes started - dynamips is CPU-bound, expect ~13%/node")


if __name__ == "__main__":
    main()
