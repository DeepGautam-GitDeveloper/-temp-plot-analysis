
from flask import Flask, request, jsonify, send_from_directory
import requests
import re
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup
from urllib.parse import urljoin

app = Flask(__name__)

BASE_DIR = "."

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TEMPPlotAnalysis/1.0)"
}

OGIMET_URL = "https://www.ogimet.com/display_sondc.php"


@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/api/health")
def health():
    return jsonify({
        "status": "OK",
        "service": "TEMP Plot OGIMET API"
    })


@app.route("/api/station/<station_id>")
def station_lookup(station_id):
    if not re.fullmatch(r"\d{5}", station_id):
        return jsonify({"error": "Enter a valid 5-digit WMO station number"}), 400

    return jsonify({
        "found": True,
        "station_code": station_id,
        "message": "Station number accepted. OGIMET report lookup is separate."
    })


def parse_utc(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc
        )
    except (ValueError, TypeError):
        return None


def fetch_ogimet(session, station, obs_type, start, end):
    reports = []
    current = start

    # Search in bounded daily windows to avoid oversized requests.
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

        if response.url.startswith("https://www.ogimet.com/"):
            reports.append(response.text)

        current = day_end + timedelta(minutes=1)

    return "\n".join(reports)


@app.route("/api/ogimet-sounding")
def ogimet_sounding():

    station = request.args.get("station", "").strip()
    obs_type = request.args.get("type", "TEMP").upper()

    from_date = request.args.get("from_date", "").strip()
    from_time = request.args.get("from_time", "00:00").strip()
    to_date = request.args.get("to_date", "").strip()
    to_time = request.args.get("to_time", "23:00").strip()

    if not re.fullmatch(r"\d{5}", station):
        return jsonify({"error": "Invalid 5-digit WMO station number"}), 400

    if obs_type not in ("TEMP", "PILOT"):
        return jsonify({"error": "Invalid observation type"}), 400

    start = parse_utc(from_date + " " + from_time)
    end = parse_utc(to_date + " " + to_time)

    if start is None or end is None:
        return jsonify({"error": "Invalid From/To UTC date or time"}), 400

    if start > end:
        return jsonify({"error": "From date/time cannot be later than To date/time"}), 400

    if end - start > timedelta(days=31):
        return jsonify({"error": "Maximum allowed date range is 31 days"}), 400

    try:
        session = requests.Session()
        session.headers.update(HEADERS)

        raw = fetch_ogimet(
            session,
            station,
            obs_type,
            start,
            end
        )

        if not raw.strip():
            return jsonify({
                "error": "OGIMET returned an empty response.",
                "station": station,
                "raw": ""
            }), 404

        # Keep only reports that identify the requested station.
        # Do not treat unrelated station reports as observations.
        station_pattern = re.compile(
            r"(?<!\d)" + re.escape(station) + r"(?!\d)"
        )

        matching = []
        for block in re.split(r"(?=(?:TTAA|TTBB|TTCC|TTDD|PPAA|PPBB))", raw):
            if station_pattern.search(block):
                matching.append(block.strip())

        if not matching:
            return jsonify({
                "error": "No report identifying the requested station was found in this OGIMET response.",
                "station": station,
                "type": obs_type,
                "raw": raw[:100000],
                "official_url": "https://www.ogimet.com/sond.phtml"
            }), 404

        return jsonify({
            "station": station,
            "type": obs_type,
            "from_utc": start.isoformat(),
            "to_utc": end.isoformat(),
            "report_count": len(matching),
            "raw": "\n\n".join(matching),
            "message": "Matching station report text retrieved. Verify the TEMP/PILOT bulletin before decoding."
        })

    except requests.RequestException as e:
        return jsonify({
            "error": "OGIMET connection failed: " + str(e)
        }), 502

    except Exception as e:
        app.logger.exception("OGIMET processing failed")
        return jsonify({
            "error": "Unexpected server error: " + str(e)
        }), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
