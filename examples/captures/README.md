# Offline procfs example

`interview-procfs.ndjson` is a small, sanitized capture from a standalone run of `scripts/interview.sh` on native Ubuntu at revision `17e19aa`. The collector sampled the script's bounded Python CPU worker every 100 ms for three seconds.

The publication copy relabels the one process and thread as 4242, replaces the command label, shifts timestamps by a whole number of ticks and removes the boot identifier, namespace inode, kernel release and virtual size. The sample order, deltas, RSS and accounting values are retained. It is intended for offline procfs analysis.

```bash
build/release/traceos report examples/captures/interview-procfs.ndjson
build/release/traceos aggregate --procfs examples/captures/interview-procfs.ndjson
```

The sample describes a controlled demonstration. It supplies no benchmark comparison, live kernel coverage or diagnostic ground truth. Automated kernel import tests use separate explicitly synthetic schema records. Historical benchmark captures stay outside Git.
