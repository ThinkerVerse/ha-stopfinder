"""Constants for the Stopfinder integration.

Values here are taken directly from observed Stopfinder (Transfinder) app traffic.
Live position is read from a simple REST endpoint (GET /gps?groupName=...), which
the app polls on a timer. The SignalR VehicleEventHub exists too, but the REST
endpoint is simpler, uses the same auth as every other call, and is what this
integration relies on.
"""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "stopfinder"

# --- Discovery (unauthenticated: email -> per-district API base URL) ---------
DISCOVERY_URL: Final = "https://www.mytransfinder.com/$xcom/getStopfinder.asp"

# --- App identity headers the API expects ------------------------------------
APP_VERSION: Final = "3.1.0"          # sent as x-stopfinderapp-version
RF_API_VERSION: Final = "1.1"         # sent in the token request body

# Angular HttpClient default UA from the WebView; some servers sniff this.
USER_AGENT: Final = (
    "Mozilla/5.0 (Linux; Android 10; Build/QQ3A.200605.001; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
    "Chrome/81.0.4044.117 Mobile Safari/537.36"
)

# --- REST paths (relative to the discovered base URL) ------------------------
PATH_TOKENS: Final = "/tokens"
PATH_APIVERSIONS: Final = "/systems/apiversions"
PATH_SUBSCRIBER: Final = "/action/subscribers/current"
PATH_STUDENTS: Final = "/students"
PATH_GPS: Final = "/gps"              # GET /gps?groupName={clientId}_{dataSourceId}_{busNumber}
# POST /GeoAlertNotifications/{subscriberId}?language=xx
PATH_GEO_ALERTS: Final = "/GeoAlertNotifications/"
PATH_ANNOUNCEMENTS: Final = "/announcementssent"

# --- Derived GPS status (the /gps payload has NO status field) ----------------
# The app derives status client-side too, and writes it onto the trip object as
# `gpsStatus`. These are its four values, verbatim from the bundle's enum:
#   Searching = 0, NotAvailable = 1, NoVehicleAssigned = 2, ValidGPS = 3
GPS_VALID: Final = "ValidGPS"
GPS_SEARCHING: Final = "Searching"
GPS_NOT_AVAILABLE: Final = "NotAvailable"
GPS_NO_VEHICLE: Final = "NoVehicleAssigned"

# Every state the GPS-status sensor can report, declared as its enum options.
GPS_STATUSES: Final = [
    GPS_VALID,
    GPS_SEARCHING,
    GPS_NOT_AVAILABLE,
    GPS_NO_VEHICLE,
]

# --- Auth ---------------------------------------------------------------------
# The app's HTTP interceptor refreshes on 401 *and* 203. 203 is a 2xx, so it
# never trips raise_for_status() — it has to be checked explicitly.
AUTH_FAILURE_STATUSES: Final = (203, 401)
# Refresh once the JWT is within this margin of expiry.
TOKEN_REFRESH_MARGIN_SECONDS: Final = 300

# --- Config entry keys -------------------------------------------------------
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"
CONF_DEVICE_ID: Final = "device_id"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_BASE_URI: Final = "base_uri"
CONF_CLIENT_KEYS: Final = "client_keys"
CONF_SF_CLIENT_ID: Final = "sf_client_id"
CONF_SUBSCRIBER_ID: Final = "subscriber_id"

# --- Options (per config entry, editable after setup) -------------------------
CONF_GPS_POLL_SECONDS: Final = "gps_poll_seconds"

# --- Behaviour tuning --------------------------------------------------------
# Only poll /gps while a trip's window is open:
#   [startTime - beforeTrip, finishTime + afterTrip]
DEFAULT_BEFORE_TRIP_MIN: Final = 15
DEFAULT_AFTER_TRIP_MIN: Final = 15

# How often to re-evaluate which trips are active (open/close the poll window).
# Purely local except at day rollover, so this costs nothing to run often; the
# cost of running it *rarely* is that a window can open up to this late.
SCHEDULE_TICK_SECONDS: Final = 60
SCHEDULE_TICK_SECONDS_MIN: Final = 30
SCHEDULE_TICK_SECONDS_MAX: Final = 600
CONF_SCHEDULE_TICK_SECONDS: Final = "schedule_tick_seconds"

# How often to poll /gps while at least one trip is active.
#
# The app's own REST poll is 60s, but that is only the *fallback* it degrades to
# when its SignalR hub is disconnected — normally it receives pushed vehicle
# events as they happen, which is why the app's map moves more often than once a
# minute. Being REST-only, matching 60s would make the app's worst case our
# normal case, so we poll faster than that during a live trip and not at all
# outside one. Tunable per config entry; the timer only exists while a window is
# open.
GPS_POLL_SECONDS: Final = 10
GPS_POLL_SECONDS_MIN: Final = 10
GPS_POLL_SECONDS_MAX: Final = 300
# A fix older than this is treated as stale -> entity unavailable. Guards against
# the endpoint returning a last-known/yesterday position outside a live run.
# 300s is the app's own constant: it drops the bus from the map with the reason
# "Has not received vehicle events in 5 minutes".
GPS_STALE_AFTER_SECONDS: Final = 300

# --- Geo alerts ---------------------------------------------------------------
# The app refreshes these every 60s — interval(4 * CACHE_LIFETIME_MINUTES * 1000)
# with CACHE_LIFETIME_MINUTES = 15 — but the app also gets them by push, so 60s
# is only its floor. We have no push, so polling faster is the only way to close
# the gap. Checked on the in-window timer, so it never runs outside a trip.
GEO_ALERT_POLL_SECONDS: Final = 20
GEO_ALERT_POLL_SECONDS_MIN: Final = 10
GEO_ALERT_POLL_SECONDS_MAX: Final = 300
CONF_GEO_ALERT_POLL_SECONDS: Final = "geo_alert_poll_seconds"

DEFAULT_LANGUAGE: Final = "en"

# Fired on the HA event bus when a geo alert we have not seen before arrives.
EVENT_GEO_ALERT: Final = "stopfinder_geo_alert"

# --- Announcements ------------------------------------------------------------
# District-wide notices ("bus 233 running 20 minutes late"). Rare, so they get a
# slow interval of their own, but they are still checked only inside a trip
# window. The window opens beforeTrip minutes ahead of the route, which is the
# lead time a late-bus notice needs. The app has no cadence to copy: it refetches
# on app resume and on UI navigation, never on an interval.
ANNOUNCEMENT_POLL_MINUTES: Final = 15
ANNOUNCEMENT_POLL_MINUTES_MIN: Final = 5
ANNOUNCEMENT_POLL_MINUTES_MAX: Final = 1440
CONF_ANNOUNCEMENT_POLL_MINUTES: Final = "announcement_poll_minutes"

# Announcements get a window of their own, wider than the trip windows, because
# the notice that matters ("bus running late") is posted well before the bus is
# due. It brackets the day's trips: opens this many hours before the first trip
# starts, closes this many hours after the last one finishes. Set both to 0 to
# confine announcements to the trip windows themselves.
ANNOUNCEMENT_LEAD_HOURS: Final = 3
ANNOUNCEMENT_TRAIL_HOURS: Final = 3
ANNOUNCEMENT_WINDOW_HOURS_MIN: Final = 0
ANNOUNCEMENT_WINDOW_HOURS_MAX: Final = 12
CONF_ANNOUNCEMENT_LEAD_HOURS: Final = "announcement_lead_hours"
CONF_ANNOUNCEMENT_TRAIL_HOURS: Final = "announcement_trail_hours"

EVENT_ANNOUNCEMENT: Final = "stopfinder_announcement"

# --- Vehicle substitution -----------------------------------------------------
# Dispatch can swap the bus mid-day (`vehicleSubstitutionEnabled`), and the
# roster's busNumber is what the /gps groupName is built from. The app keeps up
# because it re-fetches the roster every CACHE_LIFETIME_MINUTES (15); refreshing
# only at day rollover leaves us polling the bus that was assigned at midnight.
ROSTER_REFRESH_MINUTES: Final = 15
ROSTER_REFRESH_MINUTES_MIN: Final = 5
ROSTER_REFRESH_MINUTES_MAX: Final = 240
CONF_ROSTER_REFRESH_MINUTES: Final = "roster_refresh_minutes"

# Fired when a trip's bus number changes within the same day. Derived from the
# roster rather than from a notification, so it does not depend on a channel we
# cannot see.
EVENT_VEHICLE_SUBSTITUTION: Final = "stopfinder_vehicle_substitution"

# The last bus number seen for each trip, persisted on the config entry so the
# comparison survives both the day boundary and a restart. Keyed
# "{riderId}:{tripId}" because that is what identifies a trip across days; the
# bus number is precisely the part that moves.
CONF_LAST_BUS_NUMBERS: Final = "last_bus_numbers"

# Raise a Home Assistant notification as well as the event. The app announces a
# substitution through a message thread, which this integration does not read, so
# without this the change is silent unless the user wires up an automation.
CONF_SUBSTITUTION_NOTIFICATION: Final = "substitution_notification"
SUBSTITUTION_NOTIFICATION: Final = True

# --- Field trip (on-demand bus) ---------------------------------------------
# A bus that is not on the roster, tracked only between Start and Stop. The
# auto-stop is a safety net so a forgotten tracker does not poll all night.
FIELD_TRIP_AUTO_STOP_HOURS: Final = 10
FIELD_TRIP_AUTO_STOP_HOURS_MIN: Final = 1
FIELD_TRIP_AUTO_STOP_HOURS_MAX: Final = 24
CONF_FIELD_TRIP_AUTO_STOP_HOURS: Final = "field_trip_auto_stop_hours"
FIELD_TRIP_BUS_NUMBER_MAX_LENGTH: Final = 16
# Entry data: the last number typed, so it survives a restart.
CONF_FIELD_TRIP_BUS_NUMBER: Final = "field_trip_bus_number"
# Entry data: "{clientId}_{dataSourceId}" from the last roster that had a
# student, so a field trip can still be looked up on a day the roster is empty.
CONF_GROUP_PREFIX: Final = "group_prefix"

# --- Delayed start ----------------------------------------------------------
# A snow delay the district does not put into the schedule: set in Home
# Assistant, it moves today's to-school trips later, and lapses at midnight.
# Entry data: {"day": "YYYY-MM-DD", "minutes": n}.
CONF_DELAYED_START: Final = "delayed_start"
DELAYED_START_OPTIONS: Final = ["0", "30", "60", "90", "120", "150", "180"]

PLATFORMS: Final = ["button", "device_tracker", "select", "sensor", "text"]
