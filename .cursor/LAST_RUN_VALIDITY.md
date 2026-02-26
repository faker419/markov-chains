# Validity of Last Successful Simulation Run

**Config:** Streamlit Simulation - Alpha=0.5, Components=13 (id=16)  
**Run time:** 2026-02-25 14:51:08  
**Horizon:** 360 days × 100 Monte Carlo runs  

---

## Pulled data (summary)

| Metric | Value |
|--------|--------|
| Total demand | 3,593,040 units |
| P10 production | 3,274,454 |
| P50 production | 3,286,261 |
| P90 production | 3,297,435 |
| Success rate | 0% (0/100 runs met demand) |
| Avg production | 3,285,802 |
| Avg total downtime (all machines) | 1,538,171 min |
| Avg electronic wait (all machines) | 185,539 min |
| Avg thermal wait (all machines) | 7,912 min |
| Avg material starvation (all machines) | 1,538,171 min |

Sample runs: shortfall ~297k–319k per run; material starvation ~1,537k–1,539k min per run.

---

## Thoughts on validity

### 1. **Results are internally consistent**

- **Production level:** Average production (~3.29M) is about **91.5%** of demand (3.59M). Shortfall is ~300k units every run. That fits a capacity-limited system that is slightly under demand.
- **Tight spread:** P10–P90 production range is only ~23k (3.27M–3.30M). So run-to-run variation is small. That is plausible if:
  - The main limit is **structural** (e.g. injector capacity vs stretch capacity), and
  - Random elements (e.g. power) have limited impact on the bottleneck.
- **Material starvation ≈ total downtime:** Avg material starvation (1,538,171 min) and avg total downtime (1,538,171 min) are effectively the same. So most recorded “downtime” in the sim is stretchers idle for lack of preforms, not power/reboot/thermal. That matches the intended behaviour: stretchers are the constrained resource and they sit idle when the preform buffer is empty.

### 2. **Bottleneck story is plausible**

- Demand is for **13 stretch (INJECTION_STRETCH) components**; preforms come from **IM1/IM10** only.
- High material starvation and “stretcher waiting for preforms” message indicate the model is correctly identifying **preform supply** as the limit (injectors can’t keep the buffer full enough for stretchers to hit demand).
- So the **qualitative** conclusion—“you’re short by ~8.5% and the limit is preform availability”—is valid and useful.

### 3. **What to treat with care**

- **Absolute numbers:** Production and demand are in “units” over 360 days. Validity of the **level** (e.g. 3.59M demand) depends on how well component demands in the UI/DB reflect real targets. The sim is consistent with whatever demand you gave it; it doesn’t validate that the demand figure itself is correct.
- **Power model:** With only DowntimeEvent (no ProductionHistory), power failure probability is a **fixed default** (e.g. 0.01 per check). Alpha is not used there. So the share of downtime that is “power” vs “material starvation” in the code is as implemented; the **real** power behaviour may differ.
- **Low variance:** The very narrow P10–P90 band could mean:
  - The bottleneck is almost deterministic (e.g. fixed injector capacity), or
  - Power/random effects are small relative to that bottleneck, or
  - Some random factors are not yet varied (e.g. same initial_stock every run).  
  So the **distribution** of outcomes may be narrower than in reality if you later add more variability (e.g. demand uncertainty, failures, different initial stock).

### 4. **Sanity check on minutes**

- 360 days = 518,400 minutes.
- Total material_starvation is summed over **all machines** (e.g. 6 stretchers + others). So 1,538,171 min across, say, 6 stretchers ≈ 256k min per stretcher ≈ **178 days per stretcher** in starvation. So on average stretchers are idle for a large fraction of the year because of empty preform buffer. That is consistent with “injectors can’t keep up” and with production settling at ~91.5% of demand.

---

## Conclusion

- **Validity:** The run is **internally consistent** and the **bottleneck message** (preform supply / material starvation) is **plausible and well aligned** with the process flow (injection → buffer → stretch) and the fact that only IM1/IM10 feed 13 stretch components.
- **Use:** Results are **valid for relative comparison** (e.g. “we’re ~8.5% short”, “adding preform capacity or initial stock should help”) and for **bottleneck identification**. For **absolute** validity of the production and demand numbers, ensure component demands and machine/mould data match the real system.
- **Caveats:** Power model is simplified when only DowntimeEvent is used; outcome variance may be understated if you don’t yet vary demand, initial stock, or other factors across runs.
