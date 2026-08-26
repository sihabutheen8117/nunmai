# Nunmai acceptance benchmarks

The checked-in benchmark definitions are immutable, synthetic test assets for the
Nunmai golden path. They are not customer data and do not establish the final
design-partner market or business metric.

## Churn v1

`churn_v1/benchmark.json` defines a deterministic binary-classification scenario:

- predict customer churn within 30 days at an explicit as-of date;
- 3,000 training, 1,500 holdout, and 1,500 synthetic drift rows;
- seven safe at-prediction features;
- three known post-outcome leakage traps;
- six expected numeric/categorical drift signals;
- pinned SHA-256 fingerprints for every generated partition;
- a reference scoring function used only to verify benchmark signal and scoring
  mechanics, not as the future Nunmai training implementation.

Run the gate with:

```powershell
.\.venv\Scripts\python.exe scripts\run_acceptance_benchmark.py
```

The command fails when generation changes without an intentional fingerprint
update, replay differs, the time split overlaps, leakage recall drops, the
reference signal falls below its threshold, expected drift is missed, or the
documented scoring budget is exceeded.

The measured millisecond value varies by machine. The checked-in 100 ms per 1,000
rows limit is deliberately loose and validates the test method, not a production
SLO. Production payload, concurrency, hardware, and p95 targets remain open.
