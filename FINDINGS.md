# Build log and findings

Recorded during the 2026-08-04 build. These are the non-obvious results; they belong in
the README's findings and limitations sections.

## State reached

| Check | Result |
|---|---|
| 9 × c7200 dynamips nodes running | Yes, ~2.3 GB RAM total |
| OSPF area 0 adjacencies | Full mesh converged: P1 sees PE1, PE2, P2, RR1 |
| LDP sessions | Operational PE1–P1, PE1–P2, P1–P2, P1–PE2, P2–PE2 |
| PE–CE eBGP (PE1) | CUST-A (AS 65001) and CUST-B (AS 65003) both Up, 1 prefix each |
| VPNv4 to route reflector | RR1 ↔ PE1 and RR1 ↔ PE2 both Up |
| Final proof command | Not yet captured, see "outstanding" below |

## Finding 1. EVE-NG injects a startup-config only on a node's first start

EVE-NG writes a node's stored startup-config into its NVRAM the first time that node is
instantiated after `config=1` is set. If a node was **already running** when the config
flag was set, a later stop/start does **not** re-inject, the NVRAM file already exists,
so the node boots blank as `Router`.

Observed precisely: P1 and RR1 had been started before configs were pushed. They were the
only two of nine that came up unconfigured. P2, PE1, PE2 and all four CEs had their first
start after the flag was set and loaded correctly.

**Fix:** stop the node, call `wipe` (clears NVRAM and temp files), then start.

```
GET /api/labs/<lab>.unl/nodes/<id>/stop
GET /api/labs/<lab>.unl/nodes/<id>/wipe
GET /api/labs/<lab>.unl/nodes/<id>/start
```

Diagnostic signature: `%SYS-6-STARTUP CONFIG IGNORED` in the boot log, hostname stays
`Router`, and `show startup-config` returns nothing.

## Finding 2. The c7200 template ships with config-register 0x2142

`show version | include register` → `Configuration register is 0x2142`, which means
"boot and ignore NVRAM." Any config that *does* reach NVRAM is skipped on the next
reload. Set `config-register 0x2102` and `write memory` on every node, or the lab is not
reproducible across restarts, it will come up blank the next time it is powered on.

## Finding 3. CPU is the scaling limit for dynamips, not memory

| Nodes running | EVE-NG VM CPU |
|---|---|
| 3 | 40 % |
| 9 | 100 % (saturated) |

RAM was never the constraint, 9 × 256 MB ≈ 2.3 GB. CPU was. Each c7200 costs roughly
13 % of the VM's available CPU even with `idlepc 0x62f21000` applied.

Consequence: convergence timings measured on a saturated host are **not** valid data.
Before capturing any convergence metric, increase the EVE-NG VM's vCPU allocation until
idle CPU sits below ~60 % with all nine nodes up, or the numbers measure the emulator
rather than the protocol.

## Finding 4. API behaviour in EVE-NG 5.0.1-19 Community

- Networks created with `visibility:0` are silently discarded, POST returns 201 with an
  id, but a subsequent GET shows nothing and linking fails with
  `Cannot link node, invalid network_id (20033)`. Use `visibility:1`.
- Rapid successive writes to the same lab corrupt the `.unl` file. A retry loop issuing
  ~50 POSTs in quick succession left every endpoint returning error `20003`
  (unparseable lab) and the lab had to be rebuilt. **Pace lab writes ≥ 500 ms apart.**
- Guacamole enforces a per-user simultaneous console limit, and closing the browser tab
  does not release the session promptly. Plan on 2–3 consoles at a time.

## Not yet covered

- **Convergence timing.** A failover test (shut PE1's primary core link, count dropped
  packets while traffic reroutes via P2) is not included. At 100 % host CPU the result
  would reflect emulator scheduling rather than OSPF/LDP behaviour, so no figure is
  published until the host has headroom.
- **Forwarding-plane label comparison.** `show ip cef vrf CUST-A|CUST-B 192.168.20.0
  detail` would show the two label stacks directly, rather than inferring data-plane
  separation from control-plane state.
- **Persistence across power cycle.** Nodes still run the c7200 template default
  `config-register 0x2142`, so configuration is reproduced by API provisioning rather
  than from device NVRAM.
