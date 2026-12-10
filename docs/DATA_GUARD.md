# Data Guard

KAZ tracks how much internet data the PC uses, on which network and by which app, keeps a data plan per network
and warns you before the plan runs out. It is built for paying per gigabyte (mobile data, hotspots, bundles):
Windows downloads updates and syncs files in the background without saying how much it used. It is built on top
of the Windows port (see [WINDOWS_PORT.md](WINDOWS_PORT.md)) and works on Windows only.

Contributed by Olanrewaju Olamide, alongside the Windows port.

## Using it

Say it after the hotkey, type it in the HUD, or send it from the phone remote. "This network" is always the one
the PC is using for internet right now.

| Say or type | What happens |
|-------------|--------------|
| "How much data have I used today?" (or yesterday, this week, this month) | Total on the current network, plus the three apps that used the most. |
| "What's using my data?" / "Which apps used the most data this week?" | The top five apps on the current network. |
| "Set my data plan to 10 GB, renews on the 5th" | A monthly plan for the current network, renewing on the 5th. Days past the end of a short month land on its last day. |
| "I bought 1.5 GB data for 7 days" / "My data bundle is 500 MB for a week" | A bundle starting today. With no length given, a bundle lasts 30 days. |
| "How much data do I have left?" | Used, percentage, what is left and the renewal date, or how far over the plan you are. |
| "Remove my data plan" | Deletes the plan for the current network. |
| "Is this connection metered?" | Says whether Windows treats the network as metered, and how to change it. |

Setting a new plan replaces the network's old one. Data used earlier in the period counts, so a monthly plan set
on the 20th that renews on the 5th already includes everything since the 5th.

## Alerts

While KAZ runs as the daemon, it checks every 10 minutes and alerts on the HUD, by voice and on the phone (when
push notifications are on):

- **Plan thresholds:** once per plan period at 80% and at 100%.
- **Heavy apps:** when one app uses 500 MB or more within an hour, at most once every 3 hours per app. This only
  runs on networks that are metered or have a plan, so streaming at home on unlimited broadband stays quiet.

Alerts respect sleep and quiet mode, like KAZ's other proactive alerts.

## Where the numbers come from

Windows records data use per network and per app for its own Settings > Network & Internet > Data usage page. KAZ
reads those records through the WinRT `NetworkInformation` API. No admin rights or extra packages are needed, and
nothing is sent anywhere. Windows updates the records every few minutes and keeps about 30 days.

KAZ only reads whether a network is metered. Switching it needs admin rights, so KAZ tells you where the switch is
instead of changing it.

## Configuration

`config/config.yaml`, overridable per PC in the user config:

```yaml
data_guard:
  enabled: true
  check_minutes: 10
  alert_percents: [80, 100]
  spike_mb: 500
```

Changes take effect when KAZ restarts (`kaz-ai stop`, then `kaz-ai start --daemon`).

## How it works

| File | Job |
|------|-----|
| `app/desktop/data_usage.py` | `query(start, end, network)` runs one PowerShell script (passed as `-EncodedCommand`, no console window) that returns the network name, whether it is metered, total bytes and per-app bytes for the range. `app_name` turns paths and Store package ids into names ("chrome.exe" becomes Chrome). |
| `app/memory/data_plans.py` | `DataPlans`: SQLite table `data_plans`, one row per network: size, `renew_day` (monthly) or `start_date` + `days` (bundle), and the highest alert already given in the current period. `period()` works out the current period. |
| `app/tools/data_guard.py` | The `data_usage` tool, `parse_data_command` (phrases to tool arguments) and the watcher (`watch_data_usage`, `check_once`). |
| `app/main.py` | Registers the tool, starts the watcher in daemon mode, and adds a fast path in `process_user_command` so these requests answer straight from Windows without the AI. |
| `app/skills/registry.py` | Adds the tool to the desktop skill, so requests that miss the fast path still reach it. |

## Limitations

- **Windows only.** On Linux the tool says so.
- **Each answer takes a few seconds:** reading the Windows records takes about 5 s per query.
- **Plans follow the network name.** Two networks with the same name share a plan, and renaming a hotspot needs a
  new plan.
- **Plans are set for the current network only.** You can't set one for another network by name yet.
- **Totals can differ slightly from your carrier's count.** The carrier counts its own way, and Windows doesn't
  record what other devices on the hotspot use.

## Tests

`tests/test_data_guard.py` (30 tests) fakes the Windows records and never queries the real ones. It covers:
- plan periods, including short months;
- the plan store;
- app names;
- the phrase parser, including phrases it must leave alone ("what is data science", "open the database");
- every tool action;
- threshold alerts firing once per period;
- heavy-app alerts staying off on unmetered networks without a plan;
- the fast path answering without the AI.

```bash
python -m pytest tests/test_data_guard.py
```

Verified live on Windows 10 with a throwaway database:
- the day's total and top apps matched the Windows records;
- the weekly top apps, the metered status and the plan maths all came out right;
- a deliberately small plan produced the 100% alert and the heavy-app alerts.
