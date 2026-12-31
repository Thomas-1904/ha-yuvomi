# Changelog

All notable changes to this integration. Versions follow `MAJOR.MINOR.PATCH`.

## Unreleased

## 0.11.0 – 2026-12-31

Tested against a running Yuvomi 2.104.0 (and 2.101.1). Nothing the integration uses was removed; what is new appears only with a Yuvomi version that offers it.

### Added
- **Routines** (Yuvomi 2.104+) have a to-do list of their own and are no longer mixed into the tasks or counted as overdue; `yuvomi.add_task` creates one with `routine: true`.
- **Faster updates without a webhook** (Yuvomi 2.104+): changes to tasks, events and points show up after about 15 seconds instead of at the next poll – one tiny request, and data is only loaded when something changed.
- **What can I cook?** The recipes sensor lists the recipes the pantry allows (`kochbar`) and those that miss something (`es_fehlt_etwas`), from the ingredients linked to a pantry product (Yuvomi 2.104+).
- **New actions**: `yuvomi.log_recipe_eaten` (recipe into the nutrition log), `yuvomi.add_task_from_template` (both 2.104+) and `yuvomi.set_reward_goal` (2.102+).
- **Meal times**: `yuvomi.add_meal` takes `start_time` and `duration_minutes`; meals created in the meal calendar keep the chosen time (2.104+).
- **More attributes**: note of a reminder (`notiz`), kind of a yearly day (`art`: birthday, anniversary, memorial, other), what has been in the pantry longest (`am_laengsten_da`), automatic renewal and booking of subscriptions, period of the budget month, end date of medications.

### Fixed
- **Budget month from payday** (Yuvomi 2.102+): when the household's month does not start on the 1st, spending and balance showed the wrong month.
- **Meal calendar** ignored a meal's own start time and duration.
- **Medications** whose end date has passed no longer count as current.
- **Subscription paid** (button and action) names the due date, so a double tap does not book twice (2.104+).
- **Assignees**: the attribute `zugewiesen` named only the first of several people.
- **Recurrence texts** name the week: "monthly (3. Su)" instead of "monthly (Su)".

### Documentation
- Some administration in Yuvomi needs a browser sign-in since 2.104; `yuvomi.api_request` gets 403 there.

## 0.10.0 – 2026-12-23

Tested against a running Yuvomi 2.101.1 with demo data in every module: all sensors, to-do lists, calendars, buttons and actions. No path the integration uses changed, but this turned up several older mistakes.

### Fixed
- **Editing a task or event dropped people**: with several assignees, only the first one was kept when the entry was edited in Home Assistant. Now everybody stays.
- **All-day events over several days** ended one day too early in the family calendar.
- **`yuvomi.update` for recipes** cleared notes and ingredients when only something else was changed; for **events** it was refused; for **inventory items** with dates it could fail.
- **`yuvomi.housekeeper_check`** (`in`) was refused by Yuvomi because the daily rate was missing.
- **`yuvomi.loan_payment`** with an amount was refused (sent as text).
- **Done today** only counted tasks that were also due today; it now counts everything completed today.
- **Pantry list**: a changed description was silently lost; it is now saved as the note (shown as "location · note").
- **Currency**: budget, loans and shared expenses always said EUR; they now use the household currency.
- **English texts**: "Nichts geplant", "Frei" and recurrence rules were German in an English Home Assistant; a medication's stock was called "Pantry …" (now "Stock …").
- **Deadlines calendar** no longer lists payments of disabled or completed subscriptions.
- **Leaderboard and weekly points stayed at 0 with the rewards module on**: the points were read from the wrong field of Yuvomi's points history. Corrections now count, and points of a reopened task are taken back; redeeming a reward still does not lower what was earned.
- **`yuvomi.add_vital`** stored the measurement without its value, because Yuvomi names the fields differently. Entries created with it before are empty and need to be entered again. The type is now a selection of what Yuvomi knows – since 2.101 it refuses anything else (`pulse` is part of a blood pressure entry).
- **Blood pressure sensor** showed `None/None`; the **weight sensor** now converts lb, g and stone to kg.
- **`yuvomi.pin_note`** always toggled: pinning a pinned note unpinned it. It now only acts when the note is not yet as wanted.
- **Shared expenses** sensor had no value; it now shows what others owe you minus what you owe.
- **Shifts**: free days no longer count as a shift (sensor and calendar), and the sensor names the person.
- **Subscriptions per month**: disabled subscriptions no longer count; amounts use Yuvomi's own conversion to the household currency.
- **Loans, medications, inventory**: loan title and instalment, dosage and stock unit, location and end of warranty were empty.

### Added
- **`yuvomi.take_from_pantry`** (Yuvomi 2.101+): take an amount of an item out of the pantry, by name (the batch that expires first goes first) or item ID. The response says how much was taken, what is missing and what remains.
- **`yuvomi.take_recipe_from_pantry`** (Yuvomi 2.101+): subtract the ingredients of a cooked recipe. Only ingredients linked to a pantry product in Yuvomi count; the response lists the skipped ones.
- **Clearer errors**: when Yuvomi refuses a request, the message names the field.
- **Pantry units** tube, roll, box and portion ("2 Rollen") with Yuvomi 2.101+.

### Changed
- `yuvomi.reward_bonus` needs an administrator token **without scopes** since Yuvomi 2.101 (a rule of Yuvomi).

### Maintenance
- The weekly compatibility check now also reports fields Yuvomi does not know – it ignores those silently.

## 0.9.0 – 2026-12-22

### Added
- **Choose per member what Home Assistant may read.** *Manage additional members* now lists the connected members; for each you pick what is shared – **reminders** (default), **private tasks and tasks only for assignees**, **private calendar events and events only for assignees**, **private notes**, **health** – and can renew the token or remove the member, without re-entering anything else. Members connected with 0.8.0 keep what they had.
- **Family calendar** includes the private events and events only for assignees of members who share their calendar; editing and deleting them uses that member's token.
- **Notes**: private notes of members who share them; `pin_note` / `check_note_item` use the author's token for those.
- **Health per member**: members who share their health data get their own sensors (*Medications Sam*, *Prevention due Sam*, *Weight Sam*, *Blood pressure Sam*, *Calories today Sam*).
- **`add_task` with `member_id`** creates the task as that member (they become its creator, so a private task belongs to them). New entries in a connected member's own to-do list are created with their token too.
- **New blueprint "Reminders to the right phone"**: a due reminder goes only to the phone of the member it belongs to – for every connected member – with a "Dismiss" button and, for reminders on a task, "Done".
- `yuvomi_changed` events for reminders carry `remind_at_local` (local time with offset).
- **Diagnostics** list the additional members: what they share and whether their token works (never the token).
- **Points and leaderboard** count completed private tasks of members who share their tasks – Yuvomi lists only completions of tasks the caller may see.
- **Repair notice** when Yuvomi refuses a member's token (deleted or expired); it clears itself once the token works again.

### Changed
- **Reminder times with time zone (#5).** `zeit` in the reminder rows (`erinnerungen`, `anstehend`) is now a local timestamp with offset, e.g. `2026-12-17T08:00:00+01:00`. Yuvomi stores UTC without an offset, which put automations off by one or two hours; the raw value stays available as `zeit_utc`.
- README and setup dialog: in Yuvomi only administrators create API tokens – for another member create one with *Acts as* set to that member (#5).
- README: use a **household** notification channel – Yuvomi sends reminders to all household channels plus the personal channels of their member, so additional members' reminders arrive instantly too. The task option is now described as "private tasks and tasks only for assignees", which is what it always included.

## 0.8.0 – 2026-12-17

### Added
- **Additional members with their own token (#5).** Yuvomi shows a member's reminders and private tasks only to that member. Under *Options → Additional members* you can now add an API token of each further member to the same entry (member detected automatically; pick it for tokens with scopes) – no second entry with a respelled URL anymore.
  - Their pending reminders are merged into the reminders sensor and the `yuvomi_changed` events (de-duplicated by id); reminder events now also carry `created_by` / `created_by_name`, the member the reminder belongs to.
  - New attribute `anstehend` on the reminders sensor: upcoming reminders of the next 7 days of all connected members, with type, object id, time and member (`fuer`, `fuer_id`). Every reminder row now names its member as well.
  - Private tasks of a member are included only when ticked for that token (they become visible to everyone with access to Home Assistant). Completing, editing or deleting such a task from the to-do list uses that member's token.
  - `complete_task`, `dismiss_reminder`, `set_availability` and `clear_availability` take an optional `member_id` to act as that member; `dismiss_reminder` and `complete_task` pick the right token by themselves.
- **Who created a task.** The task to-do list now shows the creator per task (`erstellt_von` attribute), and the `yuvomi_changed` event carries `created_by` and `created_by_name` for tasks – e.g. to notify the creator when someone completes their task. Uses the creator name Yuvomi 2.100+ provides; on older versions the name comes from the family members.

## 0.7.0 – 2026-12-10

### Added
- **Availability (Yuvomi 2.98+).** Yuvomi lets family members share a status – available, busy, do not disturb or away – with a note and an end time. The integration now shows it as one sensor per member (*Availability Sam*), with the note and the end time as attributes; an expired status clears itself. Use it in automations, e.g. no voice announcements for someone on *Do not disturb*.
- **New services `yuvomi.set_availability` and `yuvomi.clear_availability`** set or clear your own status from Home Assistant – e.g. *busy* while the phone is in focus mode, cleared when you get home. Yuvomi only lets you change your own status, so they act on the account the API token belongs to.
- Needs no module switch and costs one request per cycle. On Yuvomi versions before 2.98 the sensors are simply not created and the integration asks again only every 10 minutes.

## 0.6.0 – 2026-11-23

### Changed
- **Much less load on the Yuvomi server.** Data that changes during the day (tasks, shopping, meals, pantry, cleaning plan, reminders, dashboard) is still fetched every cycle; data that rarely changes (birthdays, recipes, inventory, budget, health, points history, family members …) is fetched every 10 minutes, at midnight and right away after a webhook from Yuvomi or a change made in Home Assistant. The task history behind points and the leaderboard is reloaded as soon as a task changes. Requests now run side by side (up to 4 at once), so a refresh is faster too. With all modules on, this saves roughly two thirds of the requests.
- The compatibility check (*Repairs*) now also runs when Yuvomi was updated while Home Assistant kept running; the Yuvomi version is re-read every 10 minutes.

### Maintenance
- A weekly GitHub workflow checks the integration against the API description of the newest Yuvomi release (paths, request bodies, `client_api`) and opens an issue when something no longer fits.

### Fixed
- **`yuvomi.pantry_to_shopping`** added nothing: Yuvomi expects the items to transfer, and since 2.94 it refuses the request without them. The service now puts every pantry item that is empty or at/below its minimum stock on the shopping list (items already on the list are skipped by Yuvomi).

## 0.5.8 – 2026-11-21

### 🎉 Now in the official catalog 🥳
- 🎊 **Yuvomi (Community) is now part of the official HACS default catalog** – and with it the **Home Assistant Marketplace** (2026.11+). Just search for **Yuvomi** and install it, no custom repository or link needed anymore. Thanks to everyone who tested and gave feedback! 🙌🍾
- README: install instructions shortened accordingly.

### Fixed
- **`yuvomi.reward_bonus`** sent the points under the wrong field name, so Yuvomi refused every bonus. It now sends them as Yuvomi expects; negative values book a correction.
- **Maintenance done** (button and `yuvomi.complete_inventory_date`) now sends the completion date Yuvomi requires (today, or the new optional `performed_on` field); the odometer is sent as a whole number.
- **`yuvomi.housekeeper_check`** without `worker_id` now picks the housekeeper automatically when there is only one; with several, it asks for the `worker_id` instead of failing with an API error.
- **Pantry to-do list**: units typed in the item ("2 Flaschen", "500 g", "1 Packung") are translated to Yuvomi's units; unknown units are left out instead of being refused. Yuvomi 2.89 and later check every request strictly.

## 0.5.7 – 2026-11-20

### Added
- **"Verify SSL certificate" option** in the setup and in *Reconfigure*: lets the integration connect to a Yuvomi server that uses a certificate from a private CA or a self-signed one (#4).

### Changed
- Clearer setup errors: "Cannot connect" now shows the actual reason (e.g. connection refused, timeout), certificate problems get their own message with a hint, and the details are logged.

### Fixed
- After updating Yuvomi, the update entity and the device's software version kept showing the old Yuvomi version until Home Assistant was restarted. The version is now read again after Yuvomi was unreachable and whenever it changes.

## 0.5.6 – 2026-11-11

### Fixed
- Changing a task from Home Assistant (e.g. moving its due date) failed with newer Yuvomi versions (400, `rotation_pool: null`). Updates no longer send back empty fields or read-only rotation/sync fields.

### Security
- **Removed the diagnostic sensor "Webhook".** It put the webhook path into an entity state, visible to every Home Assistant user and stored in the recorder history – but the webhook id is the only thing protecting that endpoint. The URL is now shown only to administrators in the integration's options dialog. Existing installations: the entity is removed automatically. If the sensor was enabled, purge its history (Developer tools → Actions → `recorder.purge_entities`) and create a new webhook URL (option *New webhook URL*), then update the channel in Yuvomi.

### Added
- Option **New webhook URL**: generates a new secret webhook id (the old URL stops working).

### Documentation
- README: installation via the Home Assistant Marketplace (2026.11+); search first, custom repository as fallback.

## 0.5.5 – 2026-11-07

### Added
- **Leaderboard and points per member**, based on Yuvomi: points from Yuvomi's reward ledger when the Rewards module is used, otherwise the points of completed tasks (credited to whoever Yuvomi records as having done them). Sensor *Leaderboard* (this week's leader; week and month ranking as attributes) and *Points this week <name>* per member.
- **Shopping lists sorted like Yuvomi**: items grouped by category in Yuvomi's category order. New items from Home Assistant, Bring and `add_shopping_item` get a category automatically – from the household's own history in Yuvomi, otherwise from a built-in list of common articles (German/English). New service `yuvomi.sort_shopping` sorts existing uncategorized items.
- **Task list per member**: one extra to-do list per family member with only their tasks; new items are assigned to that member.
- **Edit family events** from Home Assistant (title, time, description, location). Recurring events are still edited in Yuvomi.
- **Repair notice for missing permissions**: enabled modules that get no data are listed under Settings → Repairs with the scopes the token needs.
- **Button "Ingredients of the week to shopping list"** (next 7 days; to the Bring-synced list if configured).

### Documentation
- README: voice assistant (Assist) section.

## 0.5.4 – 2026-11-07

### Maintenance
- HACS validation now runs without any ignored checks (brand images ship inside the integration).

## 0.5.3 – 2026-11-07

### Added
- **Create meals and birthdays from the calendars**: new entry in the meal-plan calendar = meal (the start time picks breakfast/lunch/snack/dinner, description = note); new entry in the birthdays calendar = birthday ("Anna (1990)" sets the year of birth). Both can also be deleted there.
- **Action buttons in the notification blueprint**: task notifications get "Done" (completes the task, recorded as done by the person who tapped) and "Tomorrow" (moves it to tomorrow). Re-import the blueprint to get them.
- GitHub issue forms for bug reports (asking for versions and the diagnostics file) and feature requests.
- **Yuvomi update check**: an update entity shows when a newer Yuvomi version is available (installed version from the instance, latest from the Yuvomi release tags on GitHub every 6 hours; link to all changes). No install button – Yuvomi is updated where it runs. Can be switched off in the options.

### Documentation
- README: note that the integration was developed with AI assistance.

### Maintenance
- Automated release workflow and Dependabot updates for the GitHub Actions.

## 0.5.2 – 2026-11-02

### Added
- **Cleaning plan as a to-do list**: due chores are open items, checking one marks it done in Yuvomi; create, rename and delete chores (description `area · 7` sets area and interval).
- **Event entity "Notification"**: one event per Yuvomi notification (title, body, url, tag, priority, task id) – usable in the automation editor without YAML.
- **Diagnostics download** without family data (counts and field names only; token, URL and webhook id redacted).
- **Reconfigure**: change URL and/or token without removing the integration.
- **Blueprints**: notifications to the assigned person; appliance finished → task.
- **Tests** (pytest) for version check, Bring sync, config flow and more, run on every push.

### Changed
- New installations no longer create the Yuvomi notification channel automatically: the option *Instant updates* now starts **off**. Creating the channel needs an administrator token without scopes, so the recommended way is a scoped token plus a channel created once by hand (see README). Existing installations keep their current setting.
- English log and error messages; error messages shown in the UI are translated (English/German).
- Module names in the setup are translated; experimental modules are marked in both languages.
- Units and names built at runtime (per-member sensors, buttons, calendar entries) follow the Home Assistant language (German or English).
- Device model "Family planner".

### Documentation
- README: manual webhook channel marked as recommended, automatic setup described as a convenient alternative with a note on the admin token's full access.
- README: note on time zones under *Known limitations*.
- README: centered header with badges, highlights, maintenance note.

## 0.5.1 – 2026-11-02 – first public version

- First public release.
