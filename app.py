
from flask import Flask, request, jsonify
from flask_cors import CORS
import requests
import re
from datetime import datetime, timedelta, timezone

app = Flask(__name__)
CORS(app)

OGIMET_URL = "https://www.ogimet.com/display_sondc.php"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Accept": "text/html,text/plain,*/*"
}


@app.route("/")
def home():
    return jsonify({
        "status": "OK",
        "service": "TEMP Plot OGIMET API"
    })


@app.route("/api/health")
def health():
    return jsonify({"status": "OK"})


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


def extract_station_reports(raw, station, obs_type):
    reports = []

    # Only retain the requested station's TEMP/PILOT header.
    pattern = re.compile(
        r"(?im)^.*(?:TEMP/PILOT|TEMP)\s+from\s+"
        + re.escape(station)
        + r"\b.*$"
    )

    lines = raw.splitlines()

    for i, line in enumerate(lines):
        if not pattern.search(line):
            continue

        block = [line]

        for next_line in lines[i + 1:]:
            if re.search(
                r"(?i)TEMP/PILOT\s+from\s+\d{5}",
                next_line
            ):
                break

            if re.search(
                r"\d{12}\s+TT(?:AA|BB|CC|DD)\s+\d{5}",
                next_line
            ):
                match = re.search(
                    r"\d{12}\s+TT(?:AA|BB|CC|DD)\s+"
                    + re.escape(station)
                    + r"\b.*",
                    next_line
                )

                if match:
                    bulletin = match.group(0)

                    # Keep TTAA and TTBB only.
                    if re.search(
                        r"\bTT(?:AA|BB)\b",
                        bulletin
                    ):
                        block.append(bulletin)

        if len(block) > 1:
            reports.append("\n".join(block))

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
        return jsonify({"error": "Invalid WMO station number"}), 400

    if obs_type not in ("TEMP", "PILOT"):
        return jsonify({"error": "Invalid observation type"}), 400

    start = parse_utc(from_date, from_time)
    end = parse_utc(to_date, to_time)

    if start is None or end is None:
        return jsonify({"error": "Invalid UTC date/time"}), 400

    if start > end:
        return jsonify({"error": "Invalid date range"}), 400

    if end - start > timedelta(days=31):
        return jsonify({"error": "Maximum range is 31 days"}), 400

    try:
        session = requests.Session()
        session.headers.update(HEADERS)

        raw = fetch_ogimet(session, station, start, end)

        if not raw.strip():
            return jsonify({
                "error": "OGIMET returned empty response",
                "station": station
            }), 404

        reports = extract_station_reports(
            raw, station, obs_type
        )

        if not reports:
            return jsonify({
                "error": "No matching TTAA/TTBB bulletin found",
                "station": station,
                "type": obs_type,
                "raw": raw[:30000]
            }), 404

        return jsonify({
            "success": True,
            "station": station,
            "type": obs_type,
            "from_date": from_date,
            "to_date": to_date,
            "report_count": len(reports),
            "raw": "\n\n".join(reports)
        })

    except requests.RequestException as e:
        app.logger.exception("OGIMET request failed")
        return jsonify({
            "error": str(e)
        }), 502

    except Exception as e:
        app.logger.exception("Unexpected error")
        return jsonify({
            "error": str(e)
        }), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
    
