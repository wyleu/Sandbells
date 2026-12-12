# Head records and backups

## Head records (`/heads/`, link "Head records" on the sandheads page)

- One record per physical head, keyed by the **number written on the head**
  (not the channel). Tick boxes: laser side built, yellow LED fitted,
  monitoring side built. "Fitted now": channel and bell.
- **Add today's readings** under a head, all optional, typed in from what the
  boot survey, sandheads and the strokes page show (the acceptance steps):
  stage, channel tested in, boot survey (head_new / fault / other) and its
  laser current, laser drive in use and the current at it, mirror test (green
  LED went out, strokes page showed strokes), PT level with the mirror
  reflecting and with it away (channel 1 only: Orange/White, GP27), threshold
  saved, pass / fail, note.
- **Save readings and graph** (big green button on the sandheads card): the
  card says which head the records put in that channel ("Head 7 (from
  records)": the head's "fitted now in channel"; none, or two, is said plainly
  and the button is off). One push saves a reading (channel, drive %, laser mA
  and threshold as shown; PT lit = the lowest PT in the graph window, PT dark
  = the highest; the note says window length and where the numbers came from)
  and a PNG of the card's graph with a title and its key, as a **graph
  picture** on that head (model HeadImage, migration heads/0002_headimage).
  Many pictures per head; the head's page lists them newest first (press one
  for full size and its reading). Works the same over Wi-Fi or USB: the save
  goes from the browser to Django. A picture is about 40-60 KB and lives in
  the database, so the whole-database backup carries it; the head records
  JSON file does **not** (use "Download the last backup" to take pictures off
  the machine). Largest picture kept: IMAGE_MAX_BYTES (1 MB).
- Nothing here talks to the Pico. ChannelMap (which bell a channel senses)
  is unchanged. A head with readings cannot be deleted by accident (PROTECT).
- Own app (`heads`, migration `heads/0001_initial`), so it does not clash
  with the `events` migration numbers on main (0004, 0005) or chimes (0003).

## Backups

Sandbells is not on all the time, so there is no fixed time of day:

1. **Automatic:** `sandbells-backup.timer` runs `manage.py sandbells_backup
   --daily` 10 minutes after every boot and hourly; at most one copy per UK
   day. Enable once with `install-steps/23-backup.sh` (or
   `./sandbells_sync_units.sh`, which enables it because step 23 does).
2. **Back up now** button on `/heads/`.
3. **Off the machine:** open `/heads/` from another computer's browser and
   press **Download the last backup** and/or **Download head records**.

Each backup is two new files in `~/sandbells-backups`
(`$SANDBELLS_BACKUP_DIR` overrides):

- `sandbells-db-<host>-<YYYY-MM-DD-HHMMSS>-<why>.sqlite3.gz`: the **whole
  database**, made with SQLite's backup API, so it is consistent while ingest
  writes (the DB is in WAL mode; copying `db.sqlite3` by hand can miss the
  newest writes).
- `sandbells-heads-…json`: Head, HeadReading, ChannelMap, HeadLevel (and on
  main HeadSweep, HeadChatter), without database ids.

Never written over an old file. The newest 30 of each kind are kept; only
files with these names are ever removed. No copy is made when free space is
under 3 x the DB size + 50 MB.

### Putting data back

- **Head records** (safe, from the page): "Add records from a file" adds only
  rows that are not already there; nothing is changed or removed; a bad file
  adds nothing; a "before-import" whole-DB copy is made first.
  Same thing: `manage.py sandbells_import_heads FILE.json`.
- **Whole database** (rare, never from the page): stop Sandbells, then
  `manage.py sandbells_restore_db FILE.sqlite3.gz` - checks the file, asks
  you to type RESTORE, saves the current DB as a "before-restore" copy, puts
  the copy in, runs migrate. Start Sandbells again.
