"""constants.py -- head records and backups (no magic numbers elsewhere)."""

HEAD_LABEL_MAX = 8          # sandswing head_store.LABEL_MAX: the number written on the head
NOTE_MAX_LEN = 200
CHOICE_MAX_LEN = 12
CHANNEL_MIN = 1
CHANNEL_MAX = 8             # sockets on the concentrator
BELL_MIN = 1
BELL_MAX = 12
DRIVE_PCT_MIN = 0
DRIVE_PCT_MAX = 100
LASER_MA_MAX = 100          # a reading above this is a typing slip
PT_V_MAX = 5                # the PT is read on a 3.3 V ADC
READINGS_SHOWN = 50         # newest readings listed on a head's page

# --- backups -----------------------------------------------------------------
BACKUP_DIR_ENV = "SANDBELLS_BACKUP_DIR"
BACKUP_DIR_NAME = "sandbells-backups"       # under the home of the user Sandbells runs as
DB_PREFIX = "sandbells-db"                  # sandbells-db-<host>-<stamp>-<why>.sqlite3.gz
DB_SUFFIX = ".sqlite3.gz"
RECORDS_PREFIX = "sandbells-heads"          # sandbells-heads-<host>-<stamp>-<why>.json
RECORDS_SUFFIX = ".json"
STAMP_FORMAT = "%Y-%m-%d-%H%M%S"            # UK local time
BACKUP_KEEP = 30                            # newest kept of each kind; older ones (only ours) removed
FREE_SPACE_FACTOR = 3                       # need this many DB sizes free ...
FREE_SPACE_MARGIN_BYTES = 50 * 1024 * 1024  # ... plus this
BACKUP_STALE_DAYS = 7                       # the page warns when the newest backup is older
WHY_BUTTON = "button"
WHY_DAILY = "daily"
WHY_BEFORE_RESTORE = "before-restore"
WHY_BEFORE_IMPORT = "before-import"
WHY_MANUAL = "manual"
WHY_CHOICES = (WHY_BUTTON, WHY_DAILY, WHY_BEFORE_RESTORE, WHY_BEFORE_IMPORT, WHY_MANUAL)
HOST_MAX_LEN = 24
COPY_CHUNK_BYTES = 1024 * 1024

# --- head records file (export / add from a file) ----------------------------
RECORDS_SCHEMA = "sandbells.head_records/v1"
RECORDS_UPLOAD_MAX_BYTES = 20 * 1024 * 1024

# --- sandheads "Save readings and graph" (capture.py) ------------------------
IMAGE_MAX_BYTES = 1024 * 1024               # largest graph PNG kept (a 900 px graph is about 50 KB)
IMAGE_CAPTION_MAX_LEN = 200
IMAGE_MIME = "image/png"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DATA_URL_PREFIX = "data:image/png;base64,"
IMAGES_SHOWN = 24                           # newest pictures on a head's page
IMAGE_CACHE_SECONDS = 24 * 60 * 60          # a saved picture never changes
ADMIN_THUMB_MAX_PX = 160                    # admin list: the thumbnail is at most this wide / tall
ADMIN_PICTURE_MAX_PX = 900                  # admin change page: the picture is at most this wide
THRESHOLD_MAX = 65535                       # the comparator threshold is a 16-bit duty
WINDOW_MS_MAX = 10 * 60 * 1000              # longest graph window the page offers is 1 minute
PT_SWING_MIN_V = 0.3                        # PT moved less than this in the window: no mirror pass in it
PT_DECIMALS = 2
MA_DECIMALS = 1
DRIVE_DECIMALS = 1
