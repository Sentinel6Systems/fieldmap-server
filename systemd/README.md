# Start the server at boot (optional)

Docker Compose restarts the container after a reboot if Docker starts.
This is the default (`restart: unless-stopped`).
Use this systemd unit if you want systemd to control the stack.

## Install

1. Copy the unit file:

   ```bash
   sudo cp systemd/tileserver.service /etc/systemd/system/
   ```

2. Edit `/etc/systemd/system/tileserver.service`.
   Set `WorkingDirectory` to the path of your clone.

3. Enable and start the unit:

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now tileserver
   ```

## Useful commands

```bash
sudo systemctl status tileserver
sudo journalctl -u tileserver -f
docker logs -f tileserver
```

## The Map Builder page

`./scripts/install.sh` installs `fieldmap-admin.service` for you, with this folder and its owner
filled in, and starts it; `./scripts/install.sh --no-builder` removes it again. By hand: copy the
file to `/etc/systemd/system/`, set `WorkingDirectory`, `User` and the path in `ExecStart` to your
clone and its owner, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now fieldmap-admin
```

To make the page ask for a code, set `ADMIN_PIN=<code>` in `.env` and restart the service.

## Software Update

`./scripts/update-setup.sh` (run by both installers, as root) installs a root-owned copy of `tools/updater.py` at
`/usr/local/lib/fieldmap-server/update-run`, `fieldmap-update.path` (it watches `<data>/admin/update-request`, which the
Software Update page touches) and `fieldmap-update.service` (a root oneshot that runs the copy: `git pull --ff-only` as
the owner of the clone, then the installer). `./scripts/update-setup.sh remove` takes them away again (`install.sh
--no-builder` does). See `docs/how-it-works.md`, "Software Update".

## Remote access for the Android app

`./scripts/remote.sh setup` (run by the installers) installs these with this folder and its owner filled in:
`fieldmap-remote.service` (pairing, the list of paired devices, the router's port), `fieldmap-share.service` (positions and
markers shared between devices; it may write only `data/share/`), `fieldmap-voice.service` (push-to-talk between
devices; it may write only `data/voice/`), `fieldmap-firewall.timer` (the server's
own firewall, refreshed every five minutes; installed by every install, also without remote access, through
`scripts/firewall.sh install`; `fieldmap-firewall.service` also runs once before Docker at every start),
`fieldmap-app-check.timer` (once a day, looks for a newer Fieldmap app; installed by `./scripts/app.sh schedule`, which the installers run, and removed with `APP_FETCH=off`),
`fieldmap-remote-update.timer` (once a week, keeps the gateway, and NetBird's client where it runs, on the pinned images of the compose file) and
`fieldmap-netbird.path` (starts or removes NetBird's container when the Remote Access page asks for it). The
service reads `REMOTE_*` from `.env`; run `./scripts/remote.sh setup` again after changing them.
