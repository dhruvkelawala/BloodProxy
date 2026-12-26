# Supervision and zero-downtime updates

Run `blood-proxy` with `--keep` under your OS supervisor so crashes recover quickly and updates do not cut active streams off.

## Start again after a crash

Stop the foreground copy first. Create the supervisor's folder if needed. Replace the paths that begin with `/absolute` with your own. Both user services start at login. After a reboot, sign in and check the listener again. For Linux before login, enable lingering with `loginctl enable-linger "$USER"`.

### macOS (launchd)

Save this as `~/Library/LaunchAgents/local.blood-proxy.plist`:

```xml
<plist version="1.0"><dict>
  <key>Label</key><string>local.blood-proxy</string>
  <key>ProgramArguments</key><array>
    <string>/absolute/proxy</string><string>--keep</string>
    <string>--config</string><string>/absolute/config.yaml</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>Umask</key><integer>63</integer>
  <key>StandardOutPath</key><string>/absolute/proxy.log</string>
  <key>StandardErrorPath</key><string>/absolute/proxy.log</string>
</dict></plist>
```

Manage the job with `launchctl`:

```sh
job="$HOME/Library/LaunchAgents/local.blood-proxy.plist"
launchctl bootstrap "gui/$(id -u)" "$job"    # start
launchctl bootout "gui/$(id -u)" "$job"      # stop until next login
rm "$job"                                    # remove after stopping
```

With `--keep` a small process, the keeper, holds the port and starts the proxy. After a crash the proxy is back in about a tenth of a second, and whoever connects meanwhile waits instead of being refused. launchd only has to look after the keeper. It leaves ten seconds between two starts and keeps trying indefinitely, so unload the job while fixing a bad config. Without the two log paths launchd drops what the proxy says, crashes included.

### Linux (systemd)

Save this as `~/.config/systemd/user/blood-proxy.service`:

```ini
[Unit]
StartLimitIntervalSec=60
StartLimitBurst=3
[Service]
ExecStart=/absolute/proxy --keep --config /absolute/config.yaml
ExecReload=/bin/kill -HUP $MAINPID
KillMode=mixed
UMask=0077
Restart=on-failure
RestartSec=2
[Install]
WantedBy=default.target
```

Manage the unit with `systemctl --user`:

```sh
systemctl --user daemon-reload
systemctl --user enable --now blood-proxy    # install and start
systemctl --user stop blood-proxy            # stop until next login or start
systemctl --user start blood-proxy           # start again
systemctl --user disable --now blood-proxy   # remove with the next two lines
rm ~/.config/systemd/user/blood-proxy.service
systemctl --user daemon-reload
```

After three starts in a minute systemd blocks the next one. Fix the config, run `systemctl --user reset-failed blood-proxy` and start again.

### In a container

Give it cores and not a share of time: with Docker `--cpuset-cpus 0-9`, say, and not `--cpus 10`. With a share, Linux freezes everything in the container for the rest of each tenth of a second in which the share is used up. In a test with 64 clients at once and a share worth ten cores, the slowest hundredth of the answers began after 66 ms. On ten cores of its own it was 9 ms, with 1.8 times as many answers a second.

### Test crash recovery

Run `python3 tools/recovery.py` after building. It uses a temporary job, account folder, pretend provider and free loopback port. It kills its own gateway mid-stream, times the next authenticated answer and checks for replay, a deliberate stop and repeated bad starts. It unloads the job and removes the folder even on Ctrl-C. If the script itself is killed, run the cleanup command it printed.

A client can see HTTP 200 and part of an answer, then a broken connection with no final event. The gateway never replays that request. Check what the provider already did before retrying.

## Update without cutting anybody off

Put the new version in the old one's place atomically, then signal the keeper:

```sh
cp build/blood-cliproxy /absolute/proxy.new && mv /absolute/proxy.new /absolute/proxy
launchctl kill HUP "gui/$(id -u)/local.blood-proxy"   # macOS
systemctl --user reload blood-proxy                   # Linux
```

The new version starts beside the old one and takes over once it is ready. The old one finishes every answer it has begun, however long that takes, and leaves. If the new version or the config is no good, the old one stays, and the log says so. The same signal takes up settings that need a restart, such as the port.

A conversation may move to another account at an update, as it may at any restart. A sign-in that was begun from the dashboard has to be begun again.
