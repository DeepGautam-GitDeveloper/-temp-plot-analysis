
import re
import html
import requests

from datetime import datetime
from flask import Flask, request, jsonify

app = Flask(__name__)

OGIMET_URL = "https://www.ogimet.com/display_sondc.php"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
}


def fetch_ogimet(station, from_date, to_date, report_type):

    if not re.fullmatch(r"\d{5}", station):
        raise ValueError("Enter a valid 5-digit WMO station number.")

    start = datetime.strptime(from_date, "%Y-%m-%d")
    end = datetime.strptime(to_date, "%Y-%m-%d")

    if end < start:
        raise ValueError("To date cannot be earlier than From date.")

    if (end - start).days > 30:
        raise ValueError("Maximum date range is 30 days.")

    if report_type not in ("TEMP", "PILOT"):
        raise ValueError("Invalid observation type.")

    params = {
        "lang": "en",
        "estado": "India",
        "tipo": "ALL",
        "ord": "DIR",
        "nil": "SI",
        "fmt": "txt",
        "ano": start.strftime("%Y"),
        "mes": start.strftime("%m"),
        "day": start.strftime("%d"),
        "hora": "00",
        "anof": end.strftime("%Y"),
        "mesf": end.strftime("%m"),
        "dayf": end.strftime("%d"),
        "horaf": "23",
        "send": "send"
    }

    response = requests.get(
        OGIMET_URL,
        params=params,
        headers=HEADERS,
        timeout=90
    )

    response.raise_for_status()

    if not response.text.strip():
        raise ValueError("OGIMET returned an empty response.")

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(response.text, "html.parser")

    for tag in soup(["script", "style"]):
        tag.decompose()

    raw = html.unescape(
        soup.get_text(separator="\n")
    )

    # Extract reports belonging to the requested station.
    lines = raw.splitlines()

    matching = []
    for line in lines:
        if re.search(
            r"(?<!\d)" + re.escape(station) + r"(?!\d)",
            line
        ):
            matching.append(line.strip())

    if not matching:
        raise ValueError(
            "No report found for this station and date range. "
            "Check the WMO station number and dates."
        )

    return "\n".join(matching), params


@app.route("/")
def home():
    return jsonify({
        "status": "OK",
        "service": "TEMP Plot OGIMET API"
    })


@app.route("/api/ogimet-sounding", methods=["GET"])
def ogimet_sounding():

    station = request.args.get("station", "").strip()

    from_date = request.args.get(
        "from_date",
        request.args.get("date", "")
    )

    to_date = request.args.get(
        "to_date",
        request.args.get("date", "")
    )

    report_type = request.args.get(
        "type", "TEMP"
    ).upper()

    try:

        raw, params = fetch_ogimet(
            station,
            from_date,
            to_date,
            report_type
        )

        return jsonify({
            "success": True,
            "station": station,
            "from_date": from_date,
            "to_date": to_date,
            "type": report_type,
            "raw": raw
        })

    except requests.RequestException as error:

        return jsonify({
            "success": False,
            "error": "OGIMET connection error: " + str(error)
        }), 502

    except Exception as error:

        return jsonify({
            "success": False,
            "error": str(error)
        }), 400


@app.route("/health")
def health():
    return jsonify({"status": "OK"})


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
