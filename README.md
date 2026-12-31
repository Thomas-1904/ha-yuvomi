<p align="center">
  <img src="brand/yuvomi-icon.png" alt="" width="120">
</p>

<h1 align="center">Yuvomi for Home Assistant</h1>

<p align="center">
  <em>Unofficial community integration – not affiliated with the Yuvomi project.<br>
  <a href="README.de.md">Deutsch</a></em>
</p>

<p align="center">
  <a href="https://github.com/Thomas-1904/ha-yuvomi/releases"><img alt="Release" src="https://img.shields.io/github/v/release/Thomas-1904/ha-yuvomi?color=7c3aed"></a>
  <a href="https://hacs.xyz"><img alt="HACS / Marketplace" src="https://img.shields.io/badge/HACS%20%2F%20Marketplace-Default-7c3aed"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/Thomas-1904/ha-yuvomi?color=7c3aed"></a>
</p>

Connects the self-hosted family planner [Yuvomi](https://github.com/ulsklyc/yuvomi) to Home Assistant. Yuvomi stays the source of truth: everything Home Assistant creates, changes or deletes is written to Yuvomi immediately, and changes made in Yuvomi show up in Home Assistant as entity states and events.

The integration talks to Yuvomi **only through the public REST API (`/api/v1`)** with an API token and the scopes listed below – the interface the Yuvomi maintainer commits to keeping stable. Every endpoint it uses is part of Yuvomi's OpenAPI specification; internal endpoints, the database or files are never touched. Questions about this integration go to this repository, not to the Yuvomi project.

**Contents:** [Highlights](#highlights) · [Requirements](#requirements) · [Installation](#installation) · [API token and scopes](#api-token-and-scopes) · [Modules and entities](#modules-and-entities) · [Options](#options) · [Keeping Home Assistant up to date](#keeping-home-assistant-up-to-date) · [Bring sync (optional)](#bring-sync-optional) · [Services](#services) · [Events](#events) · [Voice assistant (Assist)](#voice-assistant-assist) · [Blueprints](#blueprints) · [Troubleshooting](#troubleshooting) · [Diagnostics](#diagnostics) · [Removal](#removal) · [Known limitations](#known-limitations) · [Maintenance](#maintenance) · [License](#license)

## Highlights

- ✅ **Tasks, shopping lists, pantry** as Home Assistant to-do lists – create, edit, complete, delete
- 📅 **Calendars** for family events, meal plan and birthdays
- 🧹 **Cleaning plan** with a "done" button per chore
- 🛒 **Bring sync** – keep a Yuvomi shopping list and Bring in step, both ways
- ⚡ **Near-instant updates** via a Yuvomi notification channel (webhook)
- 🔔 **Events** for your own automations, e.g. notifications to the right phone

## Requirements

- Yuvomi **2.79 or newer**, **2.84+ recommended**: from 2.84 Yuvomi reports its API generation (`client_api` in `/api/v1/version`), which the integration checks during setup and on every start. Older versions work but show a repair notice.
- Home Assistant 2025.1 or newer.

## Installation

**Marketplace (Home Assistant 2026.11 and newer):** Settings → Marketplace → search for **Yuvomi** → install *Yuvomi (Community)* → restart Home Assistant. An installation from HACS carries over automatically when you upgrade Home Assistant.

**HACS (Home Assistant 2026.10 and older):** HACS → search for **Yuvomi** → install → restart Home Assistant.

**Manual:** download `yuvomi.zip` from the latest [release](https://github.com/Thomas-1904/ha-yuvomi/releases), unpack it to `/config/custom_components/yuvomi`, restart Home Assistant.

Then: Settings → Devices & services → Add integration → **Yuvomi (Community)**, enter the URL (e.g. `http://192.168.1.10:3005`) and an API token, and pick the modules you want. If the token changes later, Home Assistant asks for the new one (re-authentication). To change the URL (or the token) yourself: Settings → Devices & services → Yuvomi → ⋮ → *Reconfigure*. The configuration is kept either way.

## API token and scopes

Create the token in Yuvomi under *Settings → API tokens*. Give it only the scopes for the modules you enable (`write` includes `read`). Modules without permission simply stay empty.

| Integration module | Scope | Notes |
|---|---|---|
| Always (members, overview) | `family:read`, `dashboard:read` | |
| Tasks | `tasks:write` | `tasks:read` for display only |
| Shopping lists | `shopping:write` | also needed for the Bring sync |
| Family calendar, Reminders, Birthdays | `calendar:write` | Yuvomi groups these three under `calendar` |
| Meal plan, Recipes | `meals:write` | |
| Pantry | `pantry:write` | |
| Inventory & maintenance | `inventory:write` | |
| Cleaning plan & housekeeper | `housekeeping:write` | |
| Waste collection | `waste:read` | |
| Budget, accounts, subscriptions, loans, shared expenses | `budget:write` | |
| Rewards & pocket money | `rewards:write` | `reward_bonus` needs an administrator token without scopes since Yuvomi 2.101; everything else works with the scope |
| Notes / Contacts / Documents / Shift schedule / Health | `notes` / `contacts` / `documents` / `schedule` / `health` | `:read` or `:write` |
| Instant updates – optional automatic channel setup | unscoped token of an **administrator** | not recommended: such a token has full access to all family data and stays stored in Home Assistant. Recommended instead: keep the scoped token and create the channel once by hand (see below) |

## Modules and entities

Tested against real data: tasks, shopping lists, pantry, family calendar, meal plan, recipes, cleaning plan, birthdays, reminders. Inventory: endpoints verified, but only with an empty inventory so far.

**Experimental** (built from the OpenAPI specification, not yet run against real data – feedback welcome): waste collection, budget/accounts/subscriptions, loans, shared expenses, rewards, notes, contacts, documents, shift schedule, health. They are marked *(experimental)* in the module list and are off by default.

| Module | Entities |
|---|---|
| Tasks | To-do list (create, edit, complete with "done by", due date/time, description, recurrence; members, assignment, priority, points, creator as attributes), one extra to-do list per member ("Tasks Sam": only their tasks; new items are assigned to them), sensors open / overdue / done today / done this week / done 30 days / completion streak / recurring tasks, one sensor per member, *Leaderboard* (leader of the week; week/month ranking with points and tasks as attributes) and *Points this week* per member – from Yuvomi's reward ledger if used, otherwise from the points of completed tasks, overdue binary sensor |
| Routines (Yuvomi 2.104+) | To-do list "Routines" of their own: repeating tasks that never become overdue. As in Yuvomi they are not listed among the tasks. Create them with `yuvomi.add_task` and `routine: true` |
| Shopping lists | One to-do list per Yuvomi list (`Milk (2 l)` sets the quantity; items grouped by category in Yuvomi's order; new items get a category automatically – from the household's history in Yuvomi or a list of common articles), open-items sensor |
| Family calendar | Calendar (read, create, edit, delete incl. series; recurring events are edited in Yuvomi), upcoming-events sensor |
| Meal plan | Calendar (meal type in the description; new entries create meals – start time picks the meal, description = note), button *Ingredients of the week to shopping list* (next 7 days, to the Bring-synced list if set, else the first list), "meal today" sensor (week as attribute) |
| Recipes | Sensor with all recipes; which ones the pantry allows as attribute `kochbar` (Yuvomi 2.104+, ingredients must be linked to a pantry product) |
| Pantry | To-do list (due = best-before, completing = used up), sensors items / low / expiring, expired binary sensor |
| Inventory & maintenance | Inventory sensor, sensor per item with next service, "done" button, deadlines calendar |
| Cleaning plan & housekeeper | To-do list *Cleaning plan* (due chores open, checking = done; new item with description `area · 7` sets area and interval in days), due-chores sensor (all chores with area, interval, last done, status as attributes), "done" button per chore, housekeeper-present binary sensor |
| Birthdays | Birthdays calendar (new entries create birthdays; "Anna (1990)" sets the year), next-birthday sensor |
| Reminders | Pending-reminders sensor, reminder-due binary sensor |
| Waste *(exp.)* | Calendar, next-collection sensors, today/tomorrow binary sensors |
| Budget, loans, shared expenses *(exp.)* | Expenses/balance this month, per-account and subscription sensors, renew button, remaining loans, shared balance |
| Rewards, notes, contacts, documents, shifts, health *(exp.)* | Pending redemptions, pinned notes, contacts, expiring documents, shift-plan calendar and shifts today, medications, prevention due, weight, blood pressure, calories today |
| Availability *(Yuvomi 2.98+)* | One sensor per member: *Available*, *Busy*, *Do not disturb*, *Away* or *No status*, with note and end time as attributes. Always on, no module switch; on older Yuvomi versions the sensors are simply not created |
| Always | Update entity *Server* (shows when a newer Yuvomi version is available, see Options), event entity *Notification* (one event per Yuvomi notification, usable in the automation editor), refresh button; diagnostic sensor "Bring sync" (when configured) |

"Done by": when a task is completed from Home Assistant, the integration looks for the Yuvomi member whose name matches the logged-in Home Assistant user (full or first name).

## Options

Settings → Devices & services → Yuvomi → *Configure*:

- **Modules** to load (deselected modules remove their entities).
- **Fire change events** (`yuvomi_changed`, on by default).
- **Polling interval** in seconds (default 60, 15–3600).
- **Instant updates**: create the Yuvomi notification channel automatically. Convenient, but needs an admin token without scopes (full access to all family data) – the manual setup below is recommended. Use a **household** channel: Yuvomi sends reminders to all household channels plus the personal channels of the member they belong to, so a household channel also delivers the reminders of additional members instantly.
- **Check for new Yuvomi versions** (on by default): asks the public GitHub API every 6 hours for the latest Yuvomi release tag and shows an update under Settings → Updates. Nothing about your instance is sent.
- **Bring list** and **Yuvomi shopping list** for the Bring sync (empty = off).
- **Additional members**: Yuvomi shows reminders and private content only to the member they belong to, so with one token Home Assistant never sees those of the others. Under *Manage additional members* add an API token for **each further member** – in Yuvomi only administrators create API tokens: create one and set *Acts as* to that member (optionally limit its scopes); the member is detected automatically (for tokens with scopes, pick it from the list). Per member you choose what Home Assistant may read – changeable at any time without re-entering the token:
  - **Reminders** (on by default): their due reminders go into the reminders sensor and the `yuvomi_changed` events, upcoming ones of the next 7 days into its `anstehend` attribute (the events carry `remind_at_local`) – each with the member (`fuer`, `fuer_id`) and the time as local timestamp with offset (`zeit`; Yuvomi's raw UTC value in `zeit_utc`).
  - **Private tasks and tasks only for assignees**: in the to-do lists; completing, editing or deleting them uses that member's token.
  - **Private calendar events and events only for assignees**: in the family calendar; editing and deleting uses that member's token.
  - **Private notes**: in the notes sensors (notes module).
  - **Health**: own sensors per member, e.g. *Medications Sam*, *Weight Sam* (health module).

  Shared data is visible to **everyone with access to Home Assistant** (dashboards, history) – that's why everything except reminders is off by default. The member can additionally limit the token itself in Yuvomi. If Yuvomi refuses a member's token (deleted, expired), a notice appears under *Settings → Repairs*; renew it in the same dialog. Each extra member adds about two requests per cycle, plus one per shared area every 10 minutes.

## Keeping Home Assistant up to date

- **Polling** of all enabled modules at the configured interval.
- **Change counters**: every 15 s the integration reads `/api/v1/shopping/versions` (one tiny request) and refreshes immediately when a list changed. With Yuvomi 2.104+ the same goes for tasks, events and points (`/api/v1/dashboard/versions`) – changes show up after about 15 s even without a webhook.
- **Notification channel (recommended):** Yuvomi forwards its notifications to a Home Assistant webhook; each one arrives as the event `yuvomi_webhook` and triggers an immediate refresh. With working webhooks you can set the polling interval more generously.
  - *By hand (recommended):* open Settings → Devices & services → Yuvomi → *Configure*. The dialog shows the webhook URL. In Yuvomi, as an administrator, add a notification channel of type *Webhook* with that URL. The integration keeps working with a scoped token. Treat the URL like a password – it is shown only to administrators in this dialog, never in an entity. If it ever leaked, tick *New webhook URL* there and enter the new URL in Yuvomi.
  - *Automatic (convenient alternative):* the option *Instant updates* creates a channel of type *webhook* named "Home Assistant". This requires an administrator token without scopes, which has full access to all family data and stays stored in Home Assistant permanently.
  - Yuvomi refuses channel URLs in private networks unless `NOTIFICATION_ALLOW_PRIVATE_NETWORK=true` is set for the Yuvomi container. Without it the integration uses Home Assistant's external URL (e.g. Nabu Casa) if one is configured – notification texts then travel via that external address.
  - The channel carries *notifications* (reminders, due tasks …), not every data change. Polling remains the backstop.
- **Rate limit:** Yuvomi allows 300 requests per minute **per IP address**. Behind NAT or a reverse proxy Home Assistant may share this budget with the family's phones. The integration therefore throttles itself to 120 requests per minute and pauses automatically when Yuvomi answers `429`. A full refresh of all default modules needs about a dozen requests.

## Bring sync (optional)

In the options you can pick any Home Assistant to-do list (e.g. a Bring list from the Bring integration) to keep in sync with a Yuvomi shopping list in both directions: new items, checked/unchecked, deleted items and quantity (Yuvomi quantity ↔ Bring specification). Items are matched by name; a stored snapshot of the last sync decides which side changed. Items that are only in Bring's "recently used" list are not imported, and stay there when Yuvomi clears checked items. It runs on every change on either side and every 5 minutes; `yuvomi.sync_bring` runs it immediately, and the diagnostic sensor "Bring sync" shows the last result.

## Services

- **Generic** for every resource of the API: `yuvomi.create`, `yuvomi.get`, `yuvomi.update` (merges with the current record), `yuvomi.delete`. Sub-objects take a `parent_id` (e.g. the list for `shopping_item`).
- **Tasks & household:** `add_task`, `add_task_from_template`, `complete_task`, `complete_housekeeping`, `housekeeper_check`, `complete_inventory_date`, `dismiss_reminder`.
- **Availability (Yuvomi 2.98+):** `set_availability` (status, optional note, duration or end time – without both until midnight) and `clear_availability`. Yuvomi only lets you change your own status, so these act on the account of the main token – or, with `member_id`, on a member connected under *Additional members*. `add_task`, `complete_task` and `dismiss_reminder` take `member_id` too – `add_task` then creates the task as that member (creator), the others pick the right token by themselves for private tasks and other members' reminders. New entries in a connected member's own to-do list are created with their token as well.
- **Shopping & food:** `add_shopping_item`, `clear_checked`, `sort_shopping` (give uncategorized items a category), `add_meal`, `meals_to_shopping`, `pantry_to_shopping`, `shopping_to_pantry`, `take_from_pantry`, `take_recipe_from_pantry`, `sync_bring`.
- **Experimental modules:** `add_budget_entry`, `renew_subscription`, `loan_payment`, `reward_bonus`, `redeem_reward`, `set_reward_goal`, `pin_note`, `check_note_item`, `add_vital`, `medication_dose`, `add_nutrition`, `log_recipe_eaten`.
- `yuvomi.refresh` forces a refresh.
- `yuvomi.api_request` calls any `/api/v1/…` path directly. **This is an escape hatch:** only what is part of Yuvomi's OpenAPI specification is a supported contract – anything beyond it may break with any Yuvomi update. Since Yuvomi 2.104 some administration (appointing or changing administrators, mail server, WebDAV target, restoring a backup, two-factor) needs a browser sign-in; a token gets 403 with `browser_session_required`.

## Events

- `yuvomi_changed` for every created, updated or deleted object: `resource`, `action` (`created`/`updated`/`deleted`), `id`, `title`, `item`, `changed`, `old_status`; for tasks also `created_by` and `created_by_name` (who created it – e.g. to notify the creator when the task is done).
- `yuvomi_webhook` for incoming notifications: `data.notification` with `title`, `body`, `url`, `tag`, `priority`. The payload names no recipient – to send notifications to individual phones, use the blueprint below or your own automation.
- The event entity *Notification* fires the same notifications as event type `notification` with `title`, `body`, `url`, `tag`, `priority`, `task_id` (parsed from tag/url) and `sent_at`.

## Voice assistant (Assist)

The integration's entities work with Home Assistant's voice assistant out of the box once they are exposed (Settings → Voice assistants → Expose):

- **Built-in sentences:** "Add milk to the shopping list" and similar commands for adding items work with every shopping and task to-do list.
- **With an AI conversation agent** (e.g. OpenAI, Google, Anthropic, Ollama) also free questions such as "What's for dinner today?" (meal-plan calendar), "Which chores are due?" (cleaning-plan list), "What does Sam have to do today?" (per-member task list) or "When is Anna's birthday?" (birthdays calendar).
- Tip: give the lists clear aliases (e.g. "shopping list") in the entity settings so Assist finds them.

## Blueprints

| Blueprint | Import |
|---|---|
| Notifications to the assigned person – task notifications go only to the people the task is assigned to (with "Done" / "Tomorrow" buttons), everything else to everyone | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FThomas-1904%2Fha-yuvomi%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fyuvomi%2Fnotify_assignees.yaml) |
| Appliance finished → task – e.g. "Empty the washing machine", no duplicates while one is open | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FThomas-1904%2Fha-yuvomi%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fyuvomi%2Fappliance_done_task.yaml) |
| Reminders to the right phone – a due reminder goes only to the member it belongs to (all connected members), with "Dismiss" and, for task reminders, "Done" buttons | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FThomas-1904%2Fha-yuvomi%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fyuvomi%2Freminder_to_owner.yaml) |

## Troubleshooting

- **A module stays empty:** the token lacks that module's scope (see table) or the module is not active in Yuvomi. A repair notice under Settings → Repairs names the modules and the scopes they need.
- **Setup fails with "cannot connect" / certificate error:** the message shows the reason. For HTTPS with a certificate from your own CA or a self-signed one, untick *Verify SSL certificate* (or use `http://` inside your network).
- **Setup fails with "missing scope":** the token needs at least `family:read`.
- **Repair notice "Yuvomi update recommended" / "too old":** update Yuvomi; the notice disappears on the next start.
- **No instant updates:** check the log for "Yuvomi-Push nicht eingerichtet" (channel could not be created – token without admin rights, or no reachable URL) and Yuvomi's channel status.
- **Rate limit messages:** raise the polling interval; other devices behind the same IP count towards Yuvomi's limit too.

## Diagnostics

Settings → Devices & services → Yuvomi → ⋮ → *Download diagnostics*. The file contains the setup, the Yuvomi version, which modules respond, and per data type only the number of entries and their field names – no family data. Token, URL and webhook id are redacted. Please attach it to bug reports.

## Removal

Delete the integration under Settings → Devices & services, then remove it in HACS (or delete `custom_components/yuvomi`). A notification channel created by the integration stays in Yuvomi and can be deleted there.

## Known limitations

- Tested with one household and one Yuvomi instance (Yuvomi 2.79 and 2.84, Docker). Several Yuvomi instances in one Home Assistant should work but are untested.
- "Today" and "overdue" are calculated in Home Assistant's time zone, while Yuvomi uses the household's time zone. If the two differ, due dates can shift by one day – set both to the same time zone.
- Attribute names of the entities (e.g. `aufgaben`, `zugewiesen`, `faellig`) are German, so existing dashboards and automations keep working.

## Maintenance

This is a hobby project, maintained in my spare time as time and interest allow. Issues and pull requests are welcome, but there is no guaranteed response time or support.

This integration was developed with AI assistance (Claude by Anthropic). Concept, requirements, testing and maintenance are by Thomas-1904. Changes are reviewed and covered by automated tests, and the integration is in daily use with the author's own Yuvomi instance. A weekly automated check compares it with the API description of the newest Yuvomi release and reports differences as an issue.

## License

MIT – see [LICENSE](LICENSE). Yuvomi itself is a separate project with its own license. The icon is an original design for this integration.
