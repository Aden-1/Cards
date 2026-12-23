# Publish Cards samples

Copy a [deck](../docs/sample-content/water-cycle.json), [quiz](../docs/sample-content/water-check.json) or [collection](../docs/sample-content/earth-science.json) into this folder. Use **one UTF-8 JSON object per .json file**. Subject subfolders work too. Only add material intended for public use. Files and quiz answer keys are visible in this public repository.

1. Give each item a unique, stable `id` and title. Start the ID with a lowercase letter or digit. Use only lowercase letters, digits, hyphens and underscores, up to 100 characters.
2. Run `python -m flask check-samples` to validate the folder without publishing. To try the included examples, run `python -m flask check-samples docs/sample-content`.
3. Commit the JSON and deploy the revision. The web server scans its deployed files at startup. A GitHub push alone only publishes if it triggers a deployment. No GitHub credentials, external calls, polling, scheduled jobs or extra dynos are needed.

## What goes in a file

- Every item needs `id`, `type` and `title`. An optional `description` supports the usual text formatting. Decks and quizzes take a `tags` list, with one name per entry and no commas inside a name.
- A **deck** needs `cards`. Each card has a `question` and an `answers` list of 1–10 alternatives. Use `sortable: true` for Reorder. The array order is the correct sequence. Sample decks are featured by default; set `featured: false` to opt out. `sortable` defaults to false. Up to 500 cards per deck.
- A **quiz** needs `questions`. Each needs a `question` and an `options` list of objects with `text` and boolean `is_correct`. Mark one or two options correct. Use up to five options. A static question needs at least two. The question `type` can be `static` for fixed choices or `dynamic` for generated distractors. The `answer_mode` can be `choice` or `typed`. Defaults are choice and static, or dynamic for typed answers. Optional `pool` and `explanation` work as in the editor. The default quiz limit is 50 questions.
- A **collection** needs a `decks` list of up to 100 sample deck IDs, in display order. Include their deck files in the repository. Decks publish before collections.

Each file has a 2 MiB limit. Use JSON booleans without quotes. Invalid items are logged and skipped. Fix their files and deploy again. No partial decks or quizzes are published.

## First deployment and restarts

The release command applies the database migration. The web command calls `app:start_web()`. For a local database run `python -m flask db upgrade` and then `python -m flask --app app:start_web run`. The worker and migration commands do not run the importer.

The existing active `cards` user owns the content. Confirm this account belongs to you before first deployment. To require a specific account, set `SAMPLE_OWNER_ID` to its numeric user ID. Without a pin, a missing account is created as a standard user with a random password. An inactive account or a mismatched pin blocks publication. No file can select a different owner.

Publication is **additive**. The database remembers each ID. Moving a file, restarting, or changing an already imported file will not replace an item, reset study progress, or undo a deletion or suspension. Edit published content in Cards. A new edition needs a new ID and title. Existing Cards titles of the same type are skipped. Removing a file does not unpublish content. Check the web logs for `Sample publication` warnings.
