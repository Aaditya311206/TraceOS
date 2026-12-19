# Troubleshooting

- **WSL launch reports a missing logon session.** Open the initialized Ubuntu distribution from your signed-in Windows session and run the verification batch there.
- **PID is missing or unreadable.** Use the Linux PID from the Ubuntu terminal. Make sure the process is still running and that you have permission to observe it.
- **Scheduler wait shows as unavailable.** Run `traceos doctor`. The procfs sampler leaves waiting time unknown when scheduler accounting is disabled or unreadable.
- **The report shows no CPU interval.** A delta requires two consecutive valid samples of the same task identity. Increase duration or lower the sampling interval for short workloads.
- **A capture comparison has no metric changes.** Inspect its limitations. Captures need matching workload labels and compatible measurement settings.
- **I/O bytes are zero.** Cached reads or buffered writes can leave device-accounted storage bytes unchanged within a short window.
