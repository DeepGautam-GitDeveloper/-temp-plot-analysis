
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import requests
import re
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "*"}})

BASE_DIR = "."
OGIMET_URL = "https://www.ogimet.com/display_sondc.php"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Accept": "text/html,text/plain,application/xhtml+xml"
}


@app.route("/")
def index():
    return jsonify({
        "status": "OK",
        "service": "TEMP Plot OGIMET API"
    })


@app.route("/api/health")
def health():
    return jsonify({
        "status": "OK",
        "service": "TEMP Plot OGIMET API"
    })


def parse_utc(date_value, time_value):
    try:
        return datetime.strptime(
            date_value + " " + time_value,
            "%Y-%m-%d %H:%M"
        ).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def fetch_ogimet(session, station, start, end):
    reports = []
    current = start

    while current <= end:
        day_end = min(
            current.replace(hour=23, minute=59),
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
            timeout=45
        )

        response.raise_for_status()

        reports.append(response.text)

        current = day_end + timedelta(minutes=1)

    return "\n".join(reports)



def extract_station_reports(raw, station):
    reports = []

    header_pattern = re.compile(
        r"TEMP/PILOT\s+from\s+" + re.escape(station) +
        r"\b.*?(?=TEMP/PILOT\s+from\s+\d{5}\b|\Z)",
        re.IGNORECASE | re.DOTALL
    )

    matches = header_pattern.findall(raw)

    for report in matches:
        bulletin_pattern = re.compile(
            r"(\d{12}\s+TT(?:AA|BB|CC|DD)\s+\d{5}\s+" +
            re.escape(station) +
            r"\b.*?==)",
            re.IGNORECASE | re.DOTALL
        )

        bulletins = bulletin_pattern.findall(report)

        if bulletins:
            reports.append(
                report.splitlines()[0] + "\n" +
                "\n".join(bulletins)
            )

    return reports

@app.route("/api/ogimet-sounding", methods=["GET"])
def ogimet_sounding():

    station = request.args.get("station", "").strip()
    obs_type = request.args.get("type", "TEMP").upper()

    from_date = request.args.get("from_date", "").strip()
    from_time = request.args.get("from_time", "00:00").strip()
    to_date = request.args.get("to_date", "").strip()
    to_time = request.args.get("to_time", "23:00").strip()

    if not re.fullmatch(r"\d{5}", station):
        return jsonify({
            "error": "Invalid 5-digit WMO station number"
        }), 400

    if obs_type not in ("TEMP", "PILOT"):
        return jsonify({
            "error": "Observation type must be TEMP or PILOT"
        }), 400

    start = parse_utc(from_date, from_time)
    end = parse_utc(to_date, to_time)

    if start is None or end is None:
        return jsonify({
            "error": "Invalid From Date, From Time, To Date or To Time"
        }), 400

    if start > end:
        return jsonify({
            "error": "From date/time cannot be later than To date/time"
        }), 400

    if end - start > timedelta(days=31):
        return jsonify({
            "error": "Maximum date range is 31 days"
        }), 400

    try:
        session = requests.Session()
        session.headers.update(HEADERS)

        raw = fetch_ogimet(session, station, start, end)

        if not raw.strip():
            return jsonify({
                "error": "OGIMET returned an empty response",
                "station": station
            }), 404

        reports = extract_station_reports(raw, station)

        if not reports:
            return jsonify({
                "error": "No matching station bulletin identified. Check the station number and date range.",
                "station": station,
                "type": obs_type,
                "raw": raw[:30000],
                "official_url": "https://www.ogimet.com/sond.phtml"
            }), 404

        # Return only reports associated with the requested station.
        # The client-side decoder must still validate the bulletin groups.
        return jsonify({
            "station": station,
            "type": obs_type,
            "from_utc": start.isoformat(),
            "to_utc": end.isoformat(),
            "report_count": len(reports),
            "raw": "\n\n".join(reports),
            "message": "Matching bulletin text retrieved; decoding must be verified."
        })

    except requests.RequestException as e:
        app.logger.exception("OGIMET request failed")
        return jsonify({
            "error": "OGIMET connection failed: " + str(e)
        }), 502

    except Exception as e:
        app.logger.exception("Unexpected OGIMET error")
        return jsonify({
            "error": "Server processing error: " + str(e)
        }), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
    
