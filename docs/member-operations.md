# Private member status and update reviews

Run `/server status` with the configured host in the approved guild channel. The answer is ephemeral. It shows AMP state, a LAN query when the selected game reports ready, the observation time, and a next action. A responding LAN query cannot guarantee an external join or a free slot. Source failures leave the affected fields unknown. A legacy broker can still answer the original status request. The wake and start commands use the existing guard.

## Qualifying a title

The included manifest reader supports the Windows Enshrouded dedicated server, Steam app 2278520 and depot 2278521, under the selected instance's standard installation directory. Qualify the configured public branch, Steam stage and paths before enabling the optional catalogue comparison. Steam's local pending-update flag qualifies for five minutes after its manifest change. An installed build alone carries no claim about the latest release.

To opt into the public branch comparison, set `GUILDWAKE_STEAM_CATALOG=1` for the bot and controller. The bot requests only the fixed app record from the unaffiliated SteamCMD API mirror. Only public app metadata is queried. It validates the Windows depot and branch, limits response size, refuses redirects and uses a 15-second on-demand cache. Members see update availability. The owner can also see the installed build and catalogue observation. A stale response or contradictory builds cannot generate an executable decision. [SteamCMD API documentation](https://www.steamcmd.net/)

To display one sibling, set `GUILDWAKE_DISPLAY_SIBLING` to the same eligible profile instance name on the observer, broker, controller and bot. Leave it unset to hide siblings. The host observer reports process activity. Sibling player counts remain unknown without separately qualified occupancy telemetry. The selected game's aggregate count requires a ready AMP state and a valid Active Users metric. The existing guard independently controls starts.

## Reviewing requests

A member uses **Request update** on fresh evidence. One pending request is shared across members. **Update requests** on a new status reply retrieves that member’s requests after the original reply expires. The owner can see and page through the whole queue. A new member-created request triggers one private notification attempt to the configured owner. A missed notification remains discoverable in the queue.

A request means “please update this server.” Members see the outcome in **Update requests**. A later release on the same channel stays within the request. The owner chooses whether the game needs the update now. A fresh owner status offers **Approve and run** directly when a release is available and the selected child grants the operation. A pending request also offers **Decline**. Requests expire after seven days. The owner decision screen expires after five minutes.

Approval authorizes one attempt to install the latest release AMP resolves for the selected Enshrouded Windows public branch. The controller refreshes the catalogue on the click. The broker checks local build evidence, the selected game’s stopped state, protected workloads and the recovery copy before invoking the selected child’s fixed `Core.UpdateApplication` operation. It leaves the game stopped. A branch advance can satisfy the approval. The current implementation supports this one qualified title. Treat compatibility requirements for other games as separate owner decisions.

To qualify a deployment, check the installed AMP recipe, including secondary template and runtime stages, and confirm its stopped-state behavior. Grant the broker’s existing AMP role **Update Application** only inside the selected child. The existing controller and broker mutation gates also apply. The privileged read-only observer checks a private, root-owned mode-0700 recovery directory at `/var/lib/guildwake-recovery/selected`. Its `instance` file contains the exact selected instance root. Preserve the relative paths of `AMPConfig.conf`, `GenericModule.kvp`, `steamcmdplugin.kvp`, `enshrouded/2278520/enshrouded_server.json` and the complete `enshrouded/2278520/savegame` tree. Create and verify the copy with the target stopped. Refresh it after saves or configuration change. Requalify recipe and branch changes before replacing the copy. Protect it as a credential-bearing backup.

After approval, open **Update requests** and select the request to check progress. Verification requires an installed build at least as recent as the approval observation, the expected stopped state and a clear host guard. A missing or ambiguous receipt triggers lookup only. An unresolved attempt holds subsequent mutations for operator review.

The owner can select **Preview dry run** and then **Approve dry run** within five minutes. Only this synthetic candidate can create a host test receipt. A lost acknowledgment is resolved by read-only lookup. A fresh status reply and **Update requests** work after a bot restart. Repeated clicks cannot create another host receipt for that attempt.

## Rollout

Back up the installed code and job database. Verify the job store, protected workloads, guard and active integration services before changing them. Pause command intake during cutover, install the observer and broker before the controller and bot, and verify the existing command paths. Keep site-specific secrets and IDs outside portable profiles and test evidence. Restore the previous integration code if necessary. Keep active journals and game saves intact. Run `python -B tools/test.py` to exercise offline fixtures.
