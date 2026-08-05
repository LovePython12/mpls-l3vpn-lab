# MPLS L3VPN with Overlapping Customer Address Space

A nine-router service provider core. Two customers use identical IPv4 addressing: the
same LAN prefixes at both sites and the same PE-CE link subnets. They are kept apart by
VRFs, route distinguishers and per-VPN MPLS labels.

Built on EVE-NG with Cisco IOS 15.2(4)M11 (Dynamips c7200). Provisioned through the
EVE-NG REST API, not by hand on the canvas.

![Topology](docs/topology.png)

---

## Why the overlap matters

Most published MPLS labs give each customer unique prefixes, which does not test anything
that ordinary IP routing would not also satisfy. Carriers cannot ask customers to
renumber, and two enterprises on the same core are both likely to be using RFC 1918
space, often the same RFC 1918 space.

Assigning both customers identical addressing means any failure of isolation is
immediately visible rather than hypothetical. The lab either works or it breaks.

## The result

`PE1# show bgp vpnv4 unicast all 192.168.20.0`

```
BGP routing table entry for 65000:100:192.168.20.0/24
  Paths: (1 available, best #1, table CUST-A)
  65002
    10.0.0.12 (metric 21) from 10.0.0.100 (10.0.0.100)
      Extended Community: RT:65000:100
      Originator: 10.0.0.12, Cluster list: 10.0.0.100
      mpls labels in/out nolabel/23

BGP routing table entry for 65000:200:192.168.20.0/24
  Paths: (1 available, best #1, table CUST-B)
  65004
    10.0.0.12 (metric 21) from 10.0.0.100 (10.0.0.100)
      Extended Community: RT:65000:200
      Originator: 10.0.0.12, Cluster list: 10.0.0.100
      mpls labels in/out nolabel/24
```

The same prefix appears under two route distinguishers with different VPN labels, 23 and
24. The `Cluster list` field shows the route arrived through the reflector rather than a
direct PE-to-PE session.

### Verified by negative testing

Both CE-A2 and CE-B2 own `192.168.20.1`, so a successful ping does not identify which
router answered. To distinguish the two cases, the prefix was withdrawn from one VRF only,
by shutting CE-A2's loopback:

| | CUST-A | CUST-B |
|---|---|---|
| `show ip route vrf … 192.168.20.0` | `% Network not in table` | unchanged, label 24 |
| ping 192.168.20.1 from 192.168.10.1 | **fails** | **100 %, 52 ms** |

Same source address, same destination address, same ingress PE, different outcomes. A
single routing table cannot produce two forwarding results for one destination.

---

## Architecture

```
  CE-A1 ─┐                                                ┌─ CE-A2
 AS65001 │                   ┌── RR1 ──┐                  │ AS65002
         ├── PE1 ──┬── P1 ───┤10.0.0.100                  │
  CE-B1 ─┘         │    │    └────┬────┘                  │
 AS65003           │    │         │                       │
                   └── P2 ────────┴──── PE2 ──────────────┤
                                                          └─ CE-B2
                          AS 65000                          AS65004
```

| Layer | Protocol | Role |
|---|---|---|
| Underlay | OSPF area 0 | Loopback reachability, nothing else |
| Transport | LDP | Labels every IGP prefix; builds the LSP |
| Overlay | MP-BGP VPNv4 | Customer prefixes + VPN label + route target |
| Reflection | RR1 | Removes the PE-to-PE iBGP full mesh |
| Separation | VRF / RD / RT | Per-customer tables and import policy |

| VRF | RD | RT | Site 1 | Site 2 | PE–CE links |
|---|---|---|---|---|---|
| CUST-A | 65000:100 | 65000:100 | 192.168.10.0/24 | 192.168.20.0/24 | 172.16.1.0/30, 172.16.2.0/30 |
| CUST-B | 65000:200 | 65000:200 | **192.168.10.0/24** | **192.168.20.0/24** | **172.16.1.0/30, 172.16.2.0/30** |

Loopbacks: P1 `10.0.0.1` · P2 `10.0.0.2` · PE1 `10.0.0.11` · PE2 `10.0.0.12` · RR1 `10.0.0.100`

Design notes. The P routers run no BGP and hold no VRFs, so `show bgp vpnv4 unicast all`
on P1 returns `% BGP not active`. Adding VPNs therefore adds no state to the core. The
PE-to-RR link is not MPLS-enabled, since the reflector only carries VPNv4 NLRI and never
forwards a customer packet.

---

## Quickstart

```bash
python3 build-lab.py --host <eve-ng-ip> --start
```

Builds the lab from nothing: 9 nodes, 10 point-to-point bridges, all startup-configs
pushed and enabled *before* any node starts, then boots in waves. Asserts every bridge
has exactly two members before finishing.

Manual bring-up order if you'd rather do it yourself: `P1`,`P2` → wait for OSPF FULL and
LDP Oper → `PE1`,`PE2`,`RR1` → the four CEs.

## Repository

| Path | Contents |
|---|---|
| `REPORT.md` | Full write-up, design, validation, findings, limitations |
| `FINDINGS.md` | Build log and the non-obvious EVE-NG behaviours hit along the way |
| `build-lab.py` | REST API provisioning; encodes the gotchas as ordering and pacing rules |
| `configs/` | Per-node IOS configuration, one file per router |

## Three configuration lines decide whether this works

```
send-community extended            ! on both PEs - route targets ARE extended communities
no bgp default route-target filter ! on RR1 - a reflector with no VRFs discards VPNv4 otherwise
mpls ldp router-id Loopback0 force ! so LDP survives a physical link failure
```

Omit the second and the PEs will peer perfectly with `PfxRcd 0` forever.

## Limitations

Dynamips emulates a 7200, so forwarding performance is meaningless, only control-plane
behaviour is. Core links are 10 Mbps `PA-4E` Ethernet with no realistic speeds, queuing or
jitter. LDP only: no traffic engineering, segment routing or TI-LFA. Single AS, no
inter-AS options. Convergence timing is **not** published: the host sat at 100 % CPU with
nine emulated routers running, and any figure taken under saturation would measure the
emulator rather than the protocol.

Full limitations in [REPORT.md](REPORT.md).

## License

MIT, see [LICENSE](LICENSE).
