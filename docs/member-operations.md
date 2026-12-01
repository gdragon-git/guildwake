# Private member status and update reviews

Run `/server status` with the configured host in the approved guild channel. The answer is ephemeral. It shows AMP state, a LAN query when the selected game reports ready, the observation time, and a next action. A responding LAN query cannot guarantee an external join or a free slot. Source failures leave the affected fields unknown. A legacy broker can still answer the original status request. The wake and start commands use the existing guard.

## Qualifying a title

The included manifest reader supports the Windows Enshrouded dedicated server, Steam app 2278520 and depot 2278521, under the selected instance's standard installation directory. Qualify the configured public branch, Steam stage and paths before enabling the optional catalogue comparison. Steam's local pending-update flag qualifies for five minutes after its manifest change. An installed build alone carries no claim about the latest release.

To opt into the public branch comparison, set `GUILDWAKE_STEAM_CATALOG=1` for the bot and controller. The bot requests only the fixed app record from the unaffiliated SteamCMD API mirror. Only public app metadata is queried. It validates the Windows depot and branch, limits response size, refuses redirects and uses a 15-second on-demand cache. The reply distinguishes catalogue check time from branch publication time. A stale response or contradictory builds cannot generate an executable decision. [SteamCMD API documentation](https://www.steamcmd.net/)

To display one sibling, set `GUILDWAKE_DISPLAY_SIBLING` to the same eligible profile instance name on the observer, broker, controller and bot. Leave it unset to hide siblings. The host observer reports process activity. Sibling player counts remain unknown without separately qualified occupancy telemetry. The selected game's aggregate count requires a ready AMP state and a valid Active Users metric. The existing guard independently controls starts.

## Reviewing requests

A member uses **Request update** on fresh evidence. One pending request is shared across members. **Update requests** on a new status reply retrieves that member’s requests after the original reply expires. The owner can see and page through the whole queue. A new member-created request triggers one private notification attempt to the configured owner. A missed notification remains discoverable in the queue.

For the current AMP adapter, **Review update** shows the candidate, sources and the execution limitation. **Decline** closes the advisory. Pending advisories expire after seven days. The updater cannot pin an exact build and has no production update-dispatch route. A new title or executor needs separate qualification of candidate binding, the host guard, admission control, backups and service-state restoration.

The owner can select **Preview dry run** and then **Approve dry run** within five minutes. Only this synthetic candidate can create a host test receipt. A lost acknowledgment is resolved by read-only lookup. A fresh status reply and **Update requests** work after a bot restart. Repeated clicks cannot create another host receipt for that attempt.

## Rollout

Back up the installed code and job database. Verify the job store, protected workloads, guard and active integration services before changing them. Pause command intake during cutover, install the observer and broker before the controller and bot, and verify the existing command paths. Keep site-specific secrets and IDs outside portable profiles and test evidence. Restore the previous integration code if necessary. Keep active journals and game saves intact. Run `python -B tools/test.py` to exercise offline fixtures.
