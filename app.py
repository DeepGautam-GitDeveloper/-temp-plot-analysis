
from flask import Flask, request, jsonify
from flask_cors import CORS
import requests
import re
import logging

from datetime import datetime, timedelta, timezone
from threading import Lock

app = Flask(__name__)

# ---------------------------------------
# CONFIGURATION
# ---------------------------------------

OGIMET_URL = "https://www.ogimet.com/display_sondc.php"

MAX_RANGE_DAYS = 31
MAX_REPORTS = 100

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/120 Safari/537.36"
    ),
    "Accept": "text/plain,text/html,*/*"
}

logging.basicConfig(level=logging.INFO)

CORS(
    app,
    resources={
        r"/api/*": {
            "origins": "*"
        }
    }
)

request_lock = Lock()


# ---------------------------------------
# HOME
# ---------------------------------------

@app.route("/")
def home():

    return jsonify({
        "success": True,
        "service": "Desire Upper Air API",
        "version": "3.0",
        "status": "running"
    })


# ---------------------------------------
# HEALTH
# ---------------------------------------

@app.route("/api/health")
def health():

    return jsonify({
        "success": True,
        "status": "OK",
        "service": "Desire Upper Air API",
        "data_source": "OGIMET",
        "utc_time": datetime.now(
            timezone.utc
        ).isoformat()
    })


# ---------------------------------------
# UTC DATE/TIME PARSER
# ---------------------------------------

def parse_utc(date_value, time_value):

    try:

        parsed_date = datetime.strptime(
            date_value,
            "%Y-%m-%d"
        )

        # Accept HH:MM and HH formats.
        if ":" in time_value:

            parsed_time = datetime.strptime(
                time_value,
                "%H:%M"
            )

            hour = parsed_time.hour
            minute = parsed_time.minute

        else:

            hour = int(time_value)
            minute = 0

        if not 0 <= hour <= 23:
            return None

        if not 0 <= minute <= 59:
            return None

        return parsed_date.replace(
            hour=hour,
            minute=minute,
            second=0,
            tzinfo=timezone.utc
        )

    except (ValueError, TypeError):

        return None


# ---------------------------------------
# BULLETIN VALIDATION
# ---------------------------------------

def bulletin_codes(obs_type):

    if obs_type == "TEMP":

        return (
            "TTAA",
            "TTBB",
            "TTCC",
            "TTDD"
        )

    return (
        "PPAA",
        "PPBB",
        "PPCC",
        "PPDD"
    )


# ---------------------------------------
# FETCH OGIMET
# ---------------------------------------

def fetch_ogimet(session, start, end):

    reports = []

    current = start

    while current <= end:

        day_end = min(
            current.replace(
                hour=23,
                minute=59,
                second=0,
                microsecond=0
            ),
            end
        )

        params = {

            "lang": "en",
            "estado": "India",
            "tipo": "ALL",
            "ord": "DIR",
            "nil": "SI",
            "fmt": "txt",

            "ano": current.strftime("%Y"),
            "mes": current.strftime("%m"),
            "day": current.strftime("%d"),
            "hora": current.strftime("%H"),

            "anof": day_end.strftime("%Y"),
            "mesf": day_end.strftime("%m"),
            "dayf": day_end.strftime("%d"),
            "horaf": day_end.strftime("%H"),

            "send": "send"
        }

        response = session.get(
            OGIMET_URL,
            params=params,
            timeout=(15, 45)
        )

        response.raise_for_status()

        reports.append(response.text)

        current = day_end + timedelta(minutes=1)

    return "\n".join(reports)


# ---------------------------------------
# REPORT EXTRACTION
# ---------------------------------------

def extract_station_reports(raw, station, obs_type):

    lines = raw.splitlines()

    codes = bulletin_codes(obs_type)

    reports = []

    current_header = None
    current_bulletins = []

    # Accept bulletin headings with or without
    # a 12-digit prefix.

    bulletin_pattern = re.compile(
        r"^\s*(?:\d{12}\s+)?"
        r"(TTAA|TTBB|TTCC|TTDD|PPAA|PPBB|PPCC|PPDD)"
        r"\b",
        re.IGNORECASE
    )

    station_pattern = re.compile(
        r"\b" + re.escape(station) + r"\b"
    )

    def save_report():

        if current_header and current_bulletins:

            reports.append({

                "header": current_header,

                "bulletins": list(current_bulletins),

                "raw": "\n".join(
                    [current_header] + current_bulletins
                )

            })

    for line in lines:

        stripped = line.strip()

        if not stripped:
            continue

        # Detect station header.

        station_header = re.search(
            r"(?i)\b(?:TEMP/PILOT|TEMP|PILOT)\s+from\s+"
            + re.escape(station)
            + r"\b",
            stripped
        )

        if station_header:

            save_report()

            current_header = stripped
            current_bulletins = []

            continue

        # Detect new station header.

        another_header = re.search(
            r"(?i)\b(?:TEMP/PILOT|TEMP|PILOT)\s+from\s+\d{5}\b",
            stripped
        )

        if another_header:

            save_report()

            current_header = None
            current_bulletins = []

            continue

        match = bulletin_pattern.match(stripped)

        if not match:
            continue

        code = match.group(1).upper()

        if code not in codes:
            continue

        # Bulletin must identify the requested station.
        # Check the line and the nearby bulletin content.

        if not station_pattern.search(stripped):

            continue

        if current_header is None:

            current_header = "Station " + station

        current_bulletins.append(stripped)

    save_report()

    # Remove duplicate bulletins.

    cleaned = []

    for report in reports:

        unique = list(dict.fromkeys(
            report["bulletins"]
        ))

        if unique:

            report["bulletins"] = unique

            report["raw"] = "\n".join(
                [report["header"]] + unique
            )

            cleaned.append(report)

    return cleaned


# ---------------------------------------
# OBSERVATION TIME
# ---------------------------------------

def observation_time(report):

    text = report.get("raw", "")

    match = re.search(
        r"\b(\d{2})(\d{2})\d\b",
        text
    )

    if match:

        return {

            "day": int(match.group(1)),

            "hour": int(match.group(2))

        }

    return None


# ---------------------------------------
# OGIMET ENDPOINT
# ---------------------------------------

@app.route(
    "/api/ogimet-sounding",
    methods=["GET"]
)

def ogimet_sounding():

    station = request.args.get(
        "station", ""
    ).strip()

    obs_type = request.args.get(
        "type", "TEMP"
    ).upper().strip()

    from_date = request.args.get(
        "from_date", ""
    ).strip()

    from_time = request.args.get(
        "from_time", "00:00"
    ).strip()

    to_date = request.args.get(
        "to_date", ""
    ).strip()

    to_time = request.args.get(
        "to_time", "23:00"
    ).strip()

    # Station validation.

    if not re.fullmatch(r"\d{5}", station):

        return jsonify({
            "success": False,
            "error": "Invalid 5-digit WMO station number"
        }), 400

    # Type validation.

    if obs_type not in ("TEMP", "PILOT"):

        return jsonify({
            "success": False,
            "error": "Type must be TEMP or PILOT"
        }), 400

    # Date/time validation.

    start = parse_utc(
        from_date,
        from_time
    )

    end = parse_utc(
        to_date,
        to_time
    )

    if start is None or end is None:

        return jsonify({
            "success": False,
            "error": "Invalid UTC date/time. Use YYYY-MM-DD and HH:MM."
        }), 400

    if start > end:

        return jsonify({
            "success": False,
            "error": "Start cannot be later than end"
        }), 400

    if end - start > timedelta(
        days=MAX_RANGE_DAYS
    ):

        return jsonify({
            "success": False,
            "error": "Maximum observation range is 31 days"
        }), 400

    now = datetime.now(timezone.utc)

    if end > now:

        return jsonify({
            "success": False,
            "error": "Future observation time is not allowed"
        }), 400

    # -----------------------------------
    # FETCH REPORTS
    # -----------------------------------

    try:

        with request_lock:

            with requests.Session() as session:

                session.headers.update(HEADERS)

                raw = fetch_ogimet(
                    session,
                    start,
                    end
                )

        if not raw.strip():

            return jsonify({

                "success": False,

                "error": "OGIMET returned empty response",

                "station": station,

                "type": obs_type

            }), 404

        app.logger.info(
            "OGIMET response received: %s characters",
            len(raw)
        )

        # Extract reports.

        reports = extract_station_reports(
            raw,
            station,
            obs_type
        )

        if not reports:

            app.logger.warning(
                "No matching reports. Station=%s Type=%s",
                station,
                obs_type
            )

            return jsonify({

                "success": False,

                "error": "No matching sounding bulletins found",

                "station": station,

                "type": obs_type,

                "from_date": from_date,

                "to_date": to_date,

                "raw": raw[:15000],

                "response_length": len(raw)

            }), 404

        # Limit response size.

        reports = reports[-MAX_REPORTS:]

        latest = reports[-1]

        combined_raw = "\n\n".join(
            report["raw"]
            for report in reports
        )

        # -----------------------------------
        # SUCCESS JSON RESPONSE
        # -----------------------------------

        return jsonify({

            "success": True,

            "station": station,

            "type": obs_type,

            "from_date": from_date,

            "to_date": to_date,

            "from_time": from_time,

            "to_time": to_time,

            "report_count": len(reports),

            "latest_report": latest["raw"],

            "observation_time": observation_time(
                latest
            ),

            "reports": reports,

            "raw": combined_raw,

            "message": "OGIMET reports fetched successfully"

        }), 200

    except requests.Timeout:

        app.logger.exception(
            "OGIMET request timed out"
        )

        return jsonify({

            "success": False,

            "error": "OGIMET request timed out"

        }), 504

    except requests.RequestException as e:

        app.logger.exception(
            "OGIMET connection failed"
        )

        return jsonify({

            "success": False,

            "error": "OGIMET connection failed",

            "details": str(e)

        }), 502

    except Exception:

        app.logger.exception(
            "Unexpected OGIMET processing error"
        )

        return jsonify({

            "success": False,

            "error": "Unexpected server error"

        }), 500


# ---------------------------------------
# RUN
# ---------------------------------------

if __name__ == "__main__":

    app.run(

        host="0.0.0.0",

        port=5000,

        debug=False

    )
