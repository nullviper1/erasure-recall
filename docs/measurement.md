# How to reproduce the result

Daqing Chen, *Online Retail* (2015), [UCI Machine Learning Repository](https://archive.ics.uci.edu/dataset/352/online%2Bretail), [DOI](https://doi.org/10.24432/C5BW33), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). We derive aggregate measurements from the invoice and customer columns of the UK retail workbook. Changes comprise projection, masking and modeled policy decisions. No source rows are distributed. The three-row walkthrough and 20 regression fixtures were written separately.

```sh
python scripts/evaluate.py private/retail.zip --fetch --out private/replay.json
python -m scripts.verify private/replay.json
python -m pytest --cov=recall --cov-fail-under=80 -q
```

Only the optional fetch needs network access. Omit `--fetch` for a previously downloaded ZIP. SHA-256 must match `f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b` before nested ZIP or XML parsing. The manual CI workflow repeats this check. A changed archive requires review. Do not use this parser on arbitrary uploads.

## Ground truth and limits

1. Read the original worksheet in order into temporary in-memory SQLite. Keep cancellations, repeated lines and missing values. There are 541,909 lines, 9,288 cancellation lines, 4,372 known customers and 135,080 missing customer IDs.
2. For each of 25,900 invoices reserve its first line as the parent. Exclude this line from scoring. Exclude 131,370 additional child rows with no recorded owner. Never count an unknown as a true negative. A real scope missing its parent owner must be quarantined.
3. For each of 384,639 remaining children, SQL assigns truth from the original child ID before masking. In the simulation IDs divisible by seven have approved requests. Numeric invoice IDs divisible by 19 after removing a cancellation prefix have holds. This gives 620 modeled subjects and 2,883 held target children. Row IDs with even worksheet insertion order lose their own customer ID in the lookup view.
4. Test direct ID only, invoice only and the same conflict-aware resolver used in the application. A positive means remove. Unresolved results make no removal and also appear in their own count. FPR uses FP / (FP + TN). All three returned zero FP across 341,168 negative child labels. The direct method left 192,310 rows unresolved. Full counts are in the [report](../reports/benchmark.json).
5. Group labeled children by invoice, flush after at least 2,000 rows at an invoice boundary and include the last partial batch. Compare the reconciler's projected removal counts to a plain join. For a separate sensitivity test, replace one parent per batch where a directly identified, unheld, unrelated child contradicts that replacement. A naive parent-only join would delete every line on that invoice. Reconciliation refused all 190 batches including other valid work. This deliberately selects detectable disagreements. Fully missing child evidence cannot expose a consistently incorrect parent.
6. Measure with `perf_counter_ns` and nearest-rank percentiles on Windows, CPython 3.12.16. The two independent runs matched on all non-timing fields. Their planning p95s were 32.9178 and 30.1759 ms. The first run had 14.0469 ms p50 and 47.7336 ms p99. The 30.298 s first run includes parsing and fault simulations. The 0.7839 ms direct and 0.8221 ms parent p95s time only a count. Plan timing includes validation of links and normalization and hashing of two images. Neither timing includes HTTP, external exports, model instantiation, human review or disk commits.

These are historical transactions with modeled decisions. There are no verified customer erasure requests or natural hold labels. The measurements support a local integration exercise. Real data drift, scope selection, authority and end-to-end latency need separate client validation.
