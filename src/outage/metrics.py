from prometheus_client import Counter, Gauge, Histogram

REPORTS = Counter(
    "outage_reports_total", "Outage report submissions by result", ["result"]
)  # result: accepted | duplicate | rejected
HTTP_LATENCY = Histogram(
    "outage_http_request_seconds",
    "HTTP request latency",
    ["method", "route", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
OUTBOX_PUBLISHED = Counter("outage_outbox_published_total", "Outbox rows published to the queue")
OUTBOX_FAILURES = Counter("outage_outbox_publish_failures_total", "Failed outbox publish attempts")
OUTBOX_BACKLOG = Gauge("outage_outbox_backlog", "Unpublished outbox rows")
OUTBOX_OLDEST_AGE = Gauge(
    "outage_outbox_oldest_age_seconds", "Age of the oldest unpublished outbox row"
)
WORKER_MESSAGES = Counter(
    "outage_worker_messages_total", "Queue messages handled by the worker", ["result"]
)  # result: grouped | duplicate | invalid | error
# The promise to dispatchers: 99% of reports are on the map within 10 seconds of arriving.
TIME_TO_GROUPED = Histogram(
    "outage_report_time_to_grouped_seconds",
    "From receiving a report to matching it to an outage",
    buckets=(0.5, 1, 2, 5, 10, 30, 60, 300, 1800),
)
INCIDENTS_OPENED = Counter("outage_incidents_opened_total", "Incidents opened by the worker")
BUILD_INFO = Gauge("outage_build_info", "Always 1; labelled with the running release", ["release"])
FAULTS_INJECTED = Counter("outage_faults_injected_total", "Requests failed on purpose (FAULT_RATE demo)")
