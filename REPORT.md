# MPLS L3VPN with Overlapping Customer Address Space
### Design, implementation and validation on Cisco IOS 15.2(4)M11

Aymane El Ansari, 4 August 2026
Platform: EVE-NG 5.0.1-19 Community · Dynamips c7200 · 9 routers · 2.3 GB RAM

---

## 1. Problem

A service provider cannot ask customers to renumber. Two enterprises buying L3VPN
service from the same carrier will both be using RFC 1918 space, and there is a good
chance they are using *the same* RFC 1918 space. The network must carry both without
either seeing the other, and without the provider core holding any customer state at all.

Most published MPLS labs quietly avoid this by giving each customer unique prefixes.
That proves nothing plain IP routing wouldn't. This build deliberately assigns both
customers **identical addressing end to end**, same LAN prefixes at both sites, and the
same PE–CE link subnets, so that any failure of isolation is immediately visible rather
than hypothetical.

**Question the lab answers:** can I prove, on the control plane *and* the data plane,
that two customers using byte-for-byte identical address space are fully separated?

---

## 2. Architecture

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
| Underlay | OSPF area 0 | Reachability between loopbacks, nothing else |
| Transport | LDP | Binds a label to every IGP prefix; builds the LSP |
| Overlay | MP-BGP VPNv4 | Carries customer prefixes + VPN label + route target |
| Reflection | RR1 | Removes the need for a PE-to-PE iBGP full mesh |
| Separation | VRF / RD / RT | Per-customer routing tables and import policy |

**Addressing, the overlap is the design.**

| VRF | RD | RT | Site 1 | Site 2 | PE–CE links |
|---|---|---|---|---|---|
| CUST-A | 65000:100 | 65000:100 | 192.168.10.0/24 | 192.168.20.0/24 | 172.16.1.0/30, 172.16.2.0/30 |
| CUST-B | 65000:200 | 65000:200 | **192.168.10.0/24** | **192.168.20.0/24** | **172.16.1.0/30, 172.16.2.0/30** |

Core loopbacks: P1 `10.0.0.1` · P2 `10.0.0.2` · PE1 `10.0.0.11` · PE2 `10.0.0.12` · RR1 `10.0.0.100`
Core links: `10.1.1.0/30` … `10.1.6.0/30`

**Two deliberate design decisions:**

1. *The P routers run no BGP and hold no VRFs.* `show bgp vpnv4 unicast all` on P1 returns
   `% BGP not active`, and that is the correct answer. P routers only swap transport
   labels; they never see a customer prefix. This is what makes L3VPN scale, adding a
   thousand VPNs adds zero state to the core.
2. *The PE→RR link is not MPLS-enabled.* RR1 is control plane only; it reflects VPNv4
   NLRI and never forwards a customer packet, so it needs IP reachability, not labels.

---

## 3. Implementation

Provisioned programmatically against the EVE-NG REST API rather than by hand on the
canvas, 9 nodes, 10 point-to-point bridges and per-node startup configs, with the
topology verified by asserting every bridge had exactly two member interfaces
(20 half-links / 10 links, no crossed cabling).

Key configuration elements:

```
! PE, per-customer VRF with matching import/export policy
ip vrf CUST-A
 rd 65000:100
 route-target both 65000:100

! PE, VPNv4 session to the reflector
router bgp 65000
 address-family vpnv4
  neighbor 10.0.0.100 activate
  neighbor 10.0.0.100 send-community extended    ! RTs ARE extended communities

! RR, reflector holds no VRFs, so it must not filter on RT
 no bgp default route-target filter
```

Three lines decide whether this works at all: `send-community extended` on the PEs,
`no bgp default route-target filter` on the reflector, and
`mpls ldp router-id Loopback0 force` so LDP sessions survive a physical link failure.

---

## 4. Validation

### 4.1 Control plane: one prefix, two VPNs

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

The same IPv4 prefix appears twice, disambiguated by route distinguisher, tagged with
different route targets, learned from different customer ASes, and, the part that
matters, assigned **different VPN labels, 23 and 24**. `Cluster list: 10.0.0.100` with
`Originator: 10.0.0.12` confirms the route arrived via reflection, not a direct PE-to-PE
session.

### 4.2 Data plane

| Test | Source | Destination | Result |
|---|---|---|---|
| CUST-A site 1 → site 2 | 192.168.10.1 (CE-A1) | 192.168.20.1 | 100 % (5/5), 48/55/68 ms |
| CUST-B site 1 → site 2 | 192.168.10.1 (CE-B1) | 192.168.20.1 | 100 % (5/5), 36/52/64 ms |

Identical source and destination addresses. Different customers. Both work, independently.

### 4.3 Negative test

Reachability alone proves nothing here: both CE-A2 and CE-B2 own `192.168.20.1`, so a
successful ping does not identify which router answered. The prefix was therefore
withdrawn from **one** VRF only, by shutting CE-A2's Loopback0.

| Observation | Before | After |
|---|---|---|
| `show ip route vrf CUST-A 192.168.20.0` | via 10.0.0.12, label 23 | **`% Network not in table`** |
| `show ip route vrf CUST-B 192.168.20.0` | via 10.0.0.12, label 24 | unchanged, label 24 |
| CE-A1 → 192.168.20.1 | 100 % | **fails** |
| CE-B1 → 192.168.20.1 | 100 % | **100 %, 52 ms** |

Same source address, same destination address, same ingress PE, one succeeds, one fails.
That asymmetry is only possible if the two customers are in genuinely separate routing
tables.

**Methodology note.** An initial run of this test was invalid: the CUST-B ping was issued
from CE-B2, whose own loopback *is* `192.168.20.1`, so it never left the router. The
1 ms round-trip against a 55 ms cross-core baseline exposed it. Repeated correctly from
CE-B1. Recorded here because the failure mode, evidence that looks like a pass, is
worth more than the pass itself.

---

## 5. Findings

**F1. Isolation is carried by the label, not the address.**
Both customers' traffic crosses the same links, the same P routers and the same LSPs. The
addresses are identical, so nothing in the IP header distinguishes them. PE2 selects the
egress CE using the VPN label alone (23 for CUST-A, 24 for CUST-B).

**F2. EVE-NG injects a startup-config only on a node's *first* boot.**
Undocumented. If a node was already instantiated when its config was
enabled, a later stop/start does **not** re-inject, the NVRAM file already exists, so it
boots blank as `Router` with `%SYS-6-STARTUP CONFIG IGNORED`. Two of nine nodes were
affected, and they were precisely the two that had been started early. The fix is `wipe`
(clears NVRAM), then start. Diagnostic signature: hostname stays `Router` and
`show startup-config` returns empty.

**F3. The c7200 template ships with config-register `0x2142`.**
Boot-and-ignore-NVRAM. Any config that does reach NVRAM is skipped on the next power
cycle, so the lab is not reproducible until `config-register 0x2102` is set and saved on
every node.

**F4. CPU is the scaling limit for dynamips, not memory.**
Memory was never near a constraint at 9 x 256 MB, about 2.3 GB total. CPU was.

| Nodes running | EVE-NG VM CPU |
|---|---|
| 3 | 40 % |
| 9 | 100 % (saturated) |

That is roughly 13 % of the VM's CPU per emulated router, with `idlepc` applied. The
consequence for timing measurements is covered under limitations.

**F5. API behaviour (EVE-NG 5.0.1-19 Community).**
Networks created with `visibility:0` are silently discarded, the POST returns 201 with an
id, a subsequent GET returns nothing, and linking then fails with
`invalid network_id (20033)`. Separately, rapid successive writes corrupt the `.unl`: a
burst of roughly 50 POSTs left every endpoint returning `20003` (unparseable lab) and the
topology had to be rebuilt. Pace lab writes ≥ 500 ms apart.

---

## 6. Limitations

- **No convergence figure is published.** A failover test (shut PE1's primary core link,
  count dropped packets while traffic reroutes via P2) was planned but not run. With the
  host at 100 % CPU the result would reflect emulator scheduling rather than OSPF or LDP
  behaviour, so the measurement is deferred until the host has headroom.
- **Reproducibility is via API provisioning, not a saved device state.** `build-lab.py`
  rebuilds the topology and pushes every startup-config from `configs/`. EVE-NG injects
  those configs at node start independently of the routers' NVRAM, which is why the lab
  reproduces cleanly even though the c7200 template's `0x2142` register would otherwise
  discard a saved config. Any change made live at a console is **not** captured, it must
  be written back into `configs/` to survive.
- **Dynamips emulates a 7200.** Forwarding performance figures would be meaningless. Only
  control-plane behaviour and protocol ordering are meaningful on this platform.
- **10 Mbps `PA-4E` Ethernet on the core**, with no realistic link speeds, queuing, jitter
  or physical failure modes.
- **LDP only**, no traffic engineering, no segment routing, no TI-LFA, no fast reroute.
- **Single AS.** No inter-AS Option A/B/C, no carrier-supporting-carrier.
- **Two customers, two sites each, one prefix per site.** No conclusions about route or
  VRF scale can be drawn from this topology.
- **Ping-based reachability testing only**, no traffic generator, no loss/latency
  measurement under load.

---

## 7. Reproducing this

```
1. Import the lab or rebuild from configs/
2. Set config-register 0x2102 on all nine nodes; write memory
3. Start P1, P2 first, wait for OSPF FULL and LDP Oper
4. Start PE1, PE2, RR1, wait for VPNv4 sessions Up
5. Start the four CEs
6. Run the validation sequence in README.md
```

If a node boots as `Router`, it hit F2, stop it, `wipe`, start.
