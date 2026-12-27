"""Invented bug reports, by the problem each one is about: what the matcher (`tldrack/finding_match.py`) is measured on.

The project in them does not exist. Each problem is told by several agents: some name the file, some the test, some only
what they saw. NEAR names the problems that are easy to take for one another: the same file, the same command or the same
words, and another bug.

TUNING is the set the cuts were chosen on. HELD_OUT was written at the same time and looked at only once they were: it
says whether the cuts hold for reports they were not chosen for. A change to the matcher is judged on both.
"""

from __future__ import annotations

TUNING: dict[str, tuple[str, ...]] = {
    # parcel/export/csv_writer.py, three bugs
    "csv-comma": (
        "csv_writer.py does not quote a field that contains a comma, so the exported row has an extra column",
        "Exported CSV rows get an extra column when a customer name has a comma in it: parcel/export/csv_writer.py never quotes fields",
        "A comma inside a field breaks the CSV export: write_row() joins the values without quoting",
        "`write_row` in parcel/export/csv_writer.py joins values with a bare comma. A value with a comma in it is not quoted and shifts the columns",
        "CSV export: customer names with commas are split over two columns",
    ),
    "csv-bom": (
        "parcel/export/csv_writer.py writes no byte order mark, so Excel shows accented letters as garbage",
        "Excel opens the exported CSV with broken accents because csv_writer.py leaves out the UTF-8 BOM",
        "Accented letters are garbled when the CSV export is opened in Excel: the file has no BOM",
        "The CSV export has no UTF-8 byte order mark and Excel garbles every accented name",
    ),
    "csv-memory": (
        "csv_writer.py builds the whole export in memory before writing, and a large account is killed for memory",
        "Exporting a large account runs out of memory: parcel/export/csv_writer.py keeps every row in a list and writes at the end",
        "The CSV export of a large account is killed: all rows are held in memory until the last one",
        "Out of memory on a big export. `write_all` in csv_writer.py collects all rows in memory first",
    ),
    # the same command, two bugs
    "sync-exit-code": (
        "`parcel sync` exits 0 when the upload fails, so CI stays green",
        "parcel sync returns exit code 0 even though the upload failed",
        "A failed upload in `parcel sync` still exits with status 0, and the CI job passes",
        "The exit code of `parcel sync` is 0 after a failed upload: cli/sync.py swallows UploadError",
    ),
    "sync-lock": (
        "`parcel sync` leaves sync.lock behind when it is interrupted, and the next run refuses to start",
        "After Ctrl-C, parcel sync does not remove sync.lock, so every later sync says another one is running",
        "A stale sync.lock blocks `parcel sync` after an interrupted run",
        "cli/sync.py never cleans up sync.lock on KeyboardInterrupt: the next `parcel sync` refuses to start",
    ),
    # two flaky tests of one file
    "test-clock": (
        "test_label_expires_at_midnight fails when the suite runs between 23:00 and midnight UTC",
        "tests/test_labels.py::test_label_expires_at_midnight is flaky: it reads the real clock and fails near midnight",
        "Flaky test near midnight UTC: test_label_expires_at_midnight compares against datetime.now()",
        "tests/test_labels.py depends on the wall clock, test_label_expires_at_midnight fails late in the evening UTC",
    ),
    "test-order": (
        "tests/test_labels.py::test_labels_are_sorted is flaky: it relies on set order and fails about one run in ten",
        "test_labels_are_sorted fails at random because the labels come out of a set in no fixed order",
        "Flaky test: test_labels_are_sorted in tests/test_labels.py compares a set's iteration order",
        "test_labels_are_sorted depends on hash order, so it fails at random with another PYTHONHASHSEED",
    ),
    # one page, three bugs
    "map-timezone": (
        "The tracking map shows delivery times in UTC instead of the viewer's time zone",
        "TrackingMap.vue formats the delivery time in UTC, not in the browser's time zone",
        "Delivery times on the tracking map are in UTC, hours off for every viewer outside it",
        "Wrong time zone on the tracking map: `format_eta` in TrackingMap.vue ignores the viewer's zone and prints UTC",
    ),
    "map-leak": (
        "TrackingMap.vue never removes its resize listener, so every visit to the tracking map adds one more",
        "Resize listeners pile up: TrackingMap.vue adds one on mount and does not remove it on unmount",
        "The tracking map leaks a window resize listener each time it is opened",
        "Memory grows when the tracking map is opened again and again: the resize listener in TrackingMap.vue is never removed",
    ),
    "map-zoom": (
        "The tracking map jumps back to the full zoom each time a position update arrives",
        "TrackingMap.vue resets the zoom on every position update, so a viewer cannot stay zoomed in",
        "Zooming in on the tracking map is undone by the next position update: `fit_bounds` runs on each one",
        "Every position update resets the map's zoom level in TrackingMap.vue",
    ),
    # one service, two bugs
    "webhook-retry": (
        "webhooks/deliver.py retries a webhook that answered 410 Gone for ever",
        "A webhook endpoint that answers 410 is retried without end, deliver.py treats every 4xx as temporary",
        "Dead webhooks are never dropped: `deliver_webhook` keeps retrying after a 410 Gone",
        "The webhook queue fills with deliveries to endpoints that answered 410 Gone, because deliver.py retries them for ever",
    ),
    "webhook-signature": (
        "webhooks/deliver.py signs the body before it is compressed, so the receiver's signature check fails",
        "Webhook signature does not match when gzip is on: `sign_body` runs before compression",
        "Receivers reject compressed webhooks: the signature covers the uncompressed body",
        "With compression on, every webhook fails its signature check since deliver.py signs the plain body",
    ),
}

HELD_OUT: dict[str, tuple[str, ...]] = {
    "login-redirect": (
        "Logging in drops the query string of the page you came from, so a shared search link opens an empty search",
        "auth/login.py redirects to the path only and loses the query string after login",
        "After login the redirect loses the query string: `safe_next_url` in auth/login.py keeps only the path",
    ),
    "login-throttle": (
        "auth/login.py counts failed logins per process, so with four workers an attacker gets four times the attempts",
        "The failed login limit is kept in memory per worker: four workers allow four times as many attempts",
        "Login throttling is per process. `FailedLogins` in auth/login.py is a plain dict that workers do not share",
    ),
    "migration-lock": (
        "Migration 0042_add_carrier locks the shipments table for minutes on a large database",
        "0042_add_carrier.sql adds a column with a default and holds a lock on shipments while it rewrites the table",
        "Running 0042_add_carrier blocks every write to shipments until the table is rewritten",
    ),
    "migration-down": (
        "The down step of 0042_add_carrier drops the wrong column, so a rollback loses the carrier notes",
        "Rolling back 0042_add_carrier.sql drops carrier_notes instead of carrier",
        "0042_add_carrier's rollback deletes carrier_notes, which the migration never added",
    ),
    "search-accents": (
        "Searching for Munchen does not find München: search/index.py does not fold accents",
        "Search misses names with accents unless the accent is typed, search/index.py indexes them unfolded",
        "The address search is accent sensitive, so an umlaut typed as a plain letter finds nothing",
    ),
    "search-deleted": (
        "Deleted parcels still show up in search until the nightly reindex",
        "search/index.py is not told about deletes, so a deleted parcel stays in the search results until the next reindex",
        "Search results list parcels that were deleted: `delete_parcel` never removes them from the index",
    ),
    "docker-root": (
        "The Docker image runs as root: the Dockerfile has no USER line",
        "Dockerfile never switches user, so the container process runs as root",
        "Container runs as root because the Dockerfile sets no USER",
    ),
    "docker-cache": (
        "The Dockerfile copies the source before it installs dependencies, so every change reinstalls them",
        "Docker builds never reuse the dependency layer: the Dockerfile has COPY . . before npm ci",
        "Every image build reinstalls all dependencies since the Dockerfile copies the whole source first",
    ),
    "date-parse": (
        "parse_pickup_date reads 03/04 as March 4 for a UK depot, so the pickup is booked for the wrong day",
        "UK depots get the wrong pickup day: `parse_pickup_date` always reads the month first",
        "Day and month are swapped for UK pickups in parse_pickup_date",
    ),
    "date-past": (
        "parse_pickup_date accepts a date in the past, and the pickup is never collected",
        "A pickup can be booked for yesterday: `parse_pickup_date` does not refuse past dates",
        "No check for past dates in parse_pickup_date, so a pickup is booked on a day that is over",
    ),
}
#: Different bugs that share a file, a command, a test file or most of their words.
NEAR: tuple[tuple[str, str], ...] = (
    ("csv-comma", "csv-bom"),
    ("csv-comma", "csv-memory"),
    ("csv-bom", "csv-memory"),
    ("sync-exit-code", "sync-lock"),
    ("test-clock", "test-order"),
    ("map-timezone", "map-leak"),
    ("map-timezone", "map-zoom"),
    ("map-leak", "map-zoom"),
    ("webhook-retry", "webhook-signature"),
    ("login-redirect", "login-throttle"),
    ("migration-lock", "migration-down"),
    ("search-accents", "search-deleted"),
    ("docker-root", "docker-cache"),
    ("date-parse", "date-past"),
)
