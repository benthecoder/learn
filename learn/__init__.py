"""Private learning store: catalog, events, weekly sheets, allowlisted export."""

SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = (1, 2)
STORE_KIND = "learn-events"
DEFAULT_STORE = "/workspace/learn-store"
TZ_NAME = "America/New_York"
EMPTY_RM = 300
DEFAULT_WINDOW_DAYS = 3
DEFAULT_STALE_AFTER_HOURS = 36

SHEET_KEYS = {
    "Chinese": "chinese",
    "AI Lab Math": "math",
    "Bible": "bible",
    "Crossword": "crossword",
}
SHEET_LABELS = {v: k for k, v in SHEET_KEYS.items()}

V1_EVENT_TYPES = (
    "sheet_issued",
    "item_shown",
    "item_set",
    "sheet_activity",
    "assessment",
)
V2_EVENT_TYPES = (
    "assignment_issued",
    "submission_received",
    "stream_linked",
    "guidance",
    "lane_changed",
    "session_deadline",
)
EVENT_TYPES = V1_EVENT_TYPES + V2_EVENT_TYPES
ACTIVITY_STATUSES = ("present", "none", "unknown")
GRADER_KINDS = ("agent", "self", "human", "script")
CERTIFIED_GRADER_KINDS = ("agent", "human", "script")
