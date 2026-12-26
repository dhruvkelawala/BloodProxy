# What wakes the proxy

These are bounds on time spent waiting when there is work to do. They
exclude scheduling, time spent processing the last event, file locks and
provider calls. A worker with no deadline can block indefinitely. A pipe
written just before a worker enters poll stays readable. Each worker
drains only its own pipe. The shared stop pipe stays readable for all of
them until shutdown.

| Waiting place | Wake source and longest wait |
| --- | --- |
| Lobby | Listener, client sockets and the worker or watcher bell. No timer with only quiet clients. Buffered requests run immediately. While reading a partial request, parting or retiring, check every 250 ms. The quiet limits are 10 s for a head, 300 s for a body, 2 s to part and 300 s to retire an idle client. |
| Request workers and the separate log and report writers | Channel send or close. A worker still gives the last client up to 2 ms to send the next small request. |
| Config and account watcher | kqueue vnode events on macOS or inotify on Linux. Reopen after an event before reading, including after atomic replacement. Recheck file stamps and walk the folder every 500 ms even without events, covering symlinks, nested files, missing paths, mounts without notifications and failed watch setup. Save changed cooldowns and report new bad or held-up files on this pass. A save that failed is tried again on the 500 ms pass only, not on a file event, since the failed one makes events of its own. |
| Moved or unavailable account folder | On a successful move, watch the new directory, replay journal and thread file before reading their state. Compare the directory with its pre-move snapshot. A missing current directory gets a new watch and another read every 500 ms. An unusable destination and unreadable files hiding accounts are retried on the first scan after 5 s. |
| Replay and Claude threads | Same watcher. Google and Codex Messages attempts ring it on return. Also check every 500 ms standalone, 200 ms under a keeper and 50 ms when retiring or retrying a busy journal. After a failed write, events still have the files read, and the write is tried again every 500 ms. Both serving workers follow and save within 200 ms each, at most 400 ms combined if events are missed. A move also schedules a 50 ms recheck. Startup and the last shutdown pass retry a busy journal every 20 ms for up to 500 ms and 3 s respectively. Re-signing a moved journal allows 50 lock retries of 20 ms. |
| Signals and handover | SIGINT, SIGTERM and SIGUSR1 write to the watcher's pipe. The keeper's life pipe also wakes it on EOF. The watcher rings the lobby on stop or retirement. A retiring lobby rings back when drained. Shutdown checks progress every 20 ms and the second stop interrupts that wait, skipping grace. The last log flush on a second stop allows 2 × 10 ms. A third stop exits in the handler. |
| Keeper | Signal pipe including SIGCHLD, worker readiness or EOF, or the next supervisor alarm. No periodic wakeup without an alarm. |
| Dashboard clerk | Dashboard request, config change, clock change or the next completed session expiry. No timer without sessions. During sign-in check redirect ports every 25 ms or other outstanding sessions every 50 ms. |
| Three sign-in workers | Dashboard delivery, including browser callbacks, wakes all three. So does the shared check, within 200 ms of a sign-in that waited for the disk being saved or replaced. Each claims ready codes under the login mutex and applies results on completion. No idle timer. |
| Three token workers | Use the keeper's next deadline up to 5 s. If still due immediately, retry in 250 ms. Reloads, new disk work, settings changes and clock jumps wake workers within 200 ms. Failed writes of tokens, sign-ins and suspensions, and renewals that never left the machine, retry after 1, 2, 4, 8, 16 and then 30 s. Earlier wakes recheck the deadline without advancing the retry. Shutdown still retries unsaved grants as directed by the keeper. |
| Google models | Next refresh after 30 min or retry after 1 min. Recheck in 200 ms if due but no usable account or seat is ready. Same early wakes as token workers. |
| General models and Codex templates | One worker each. Config change within 200 ms, remote refresh every 3 h, no timer for embedded data. An explicitly configured local file still gets its 200 ms stamp check. |
| Dashboard page and usage | Page every 3 h, spent accounts every 60 s. |
| Connection pool, memory and clocks | One shared 200 ms check. Discard stale connections after more than 90 whole seconds or a network or sleep change. On glibc trim after 3 quiet seconds. Compare wall and steady clocks and the OS suspend counter. A change over 10 ms wakes the timed background tasks to recompute their deadlines. |

The shared check runs independently of provider calls. The short waits
for partial client requests, active sign-ins, shutdown and file fallback
remain bounded even on systems whose poll timer stops during suspend.
