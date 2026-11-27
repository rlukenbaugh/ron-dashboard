# Ron's Dashboard

Private, read-only status dashboard hosted on an Ubuntu VPS. Python standard library only; no paid services or browser trackers.

Shows live host resources, selected Tailscale device presence, public website response checks every five minutes, and status changes retained for 30 days. HTTP authentication responses mean "Protected", not an application health confirmation. Login pages returning 200 only establish that the web endpoint responds. No downloader queues, media files, or application settings are changed. No external notifications are configured.

Run `python server.py`, then visit http://127.0.0.1:8787. Environment options: `DASHBOARD_BIND` (defaults to loopback), `PORT` (8787), `DASHBOARD_DATA` (data directory). On the VPS bind exclusively to its Tailscale IPv4 address. Connections use the private encrypted Tailscale network; the dashboard has no additional login, so permitted tailnet peers can access it. Do not expose to the public internet.

Deployment uses a systemd service under the existing non-root administrator, with application source under `/opt/ron-dashboard`, persistent data under `/var/lib/ron-dashboard`, automatic restart and boot startup. Logs: `journalctl -u ron-dashboard`. Revert by stopping/disabling that service; source and history can remain for recovery.

Use `python -m unittest discover -s tests` for checks. There are no dependencies, installers, or packaging steps.
