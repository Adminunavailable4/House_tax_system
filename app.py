
import json
import random
import sqlite3
from datetime import datetime
from flask import Flask, jsonify, render_template, request
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
DB_PATH = "house_tax.db"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def calculate_sas_breakdown(area, zone, category, occupancy, has_arrears=False):
    zone_rates = {"Zone A": 4.5, "Zone B": 3.2, "Zone C": 2.1}
    category_mults = {"Residential": 1.0, "Commercial": 2.2, "Mixed-Use": 1.6}
    occupancy_mults = {"Self-Occupied": 1.0, "Rented": 1.4}

    rate = zone_rates.get(zone, 3.2)
    cat_mult = category_mults.get(category, 1.0)
    occ_mult = occupancy_mults.get(occupancy, 1.0)
    combined_mult = cat_mult * occ_mult

    base_tax = round(float(area) * rate * combined_mult)
    adjustment = round(base_tax * 0.08) if has_arrears else -round(base_tax * 0.05)
    total_payable = max(500, base_tax + adjustment)

    return {
        "rate": rate,
        "combinedMult": combined_mult,
        "baseTax": base_tax,
        "adjustment": adjustment,
        "isArrear": has_arrears,
        "totalPayable": total_payable,
    }


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS citizens (
                pid TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL,
                owner_name TEXT NOT NULL,
                mobile TEXT NOT NULL,
                zone TEXT NOT NULL,
                category TEXT NOT NULL,
                area INTEGER NOT NULL,
                occupancy TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                tax_json TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pid TEXT NOT NULL,
                receipt_no TEXT NOT NULL,
                txn_id TEXT NOT NULL,
                fy TEXT NOT NULL,
                date TEXT NOT NULL,
                mode TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL,
                FOREIGN KEY (pid) REFERENCES citizens (pid)
            )
        """)

        # Seed demo account on first run
        count = conn.execute("SELECT COUNT(*) AS cnt FROM citizens").fetchone()["cnt"]
        if count == 0:
            demo_tax = calculate_sas_breakdown(1450, "Zone A", "Residential", "Self-Occupied", False)
            conn.execute(
                """
                INSERT INTO citizens
                (pid, password_hash, owner_name, mobile, zone, category, area, occupancy, status, tax_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "PID-2026-1001",
                    generate_password_hash("pass123"),
                    "Rohan Kulkarni",
                    "9845012345",
                    "Zone A",
                    "Residential",
                    1450,
                    "Self-Occupied",
                    "Pending",
                    json.dumps(demo_tax),
                ),
            )
            conn.execute(
                """
                INSERT INTO payments (pid, receipt_no, txn_id, fy, date, mode, amount, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "PID-2026-1001",
                    "RCT-2025-8841",
                    "UPI3190482711",
                    "FY 2025-26",
                    "18 May 2025",
                    "UPI (rohan.k@okicici)",
                    6420,
                    "Paid",
                ),
            )


def load_citizen_payload(conn, pid):
    row = conn.execute("SELECT * FROM citizens WHERE pid = ?", (pid,)).fetchone()
    if not row:
        return None
    hist_rows = conn.execute(
        """
        SELECT receipt_no AS receiptNo, txn_id AS txnId, fy, date, mode, amount, status
        FROM payments WHERE pid = ? ORDER BY id DESC
        """,
        (pid,),
    ).fetchall()
    return {
        "pid": row["pid"],
        "ownerName": row["owner_name"],
        "mobile": row["mobile"],
        "zone": row["zone"],
        "category": row["category"],
        "area": row["area"],
        "occupancy": row["occupancy"],
        "status": row["status"],
        "taxBreakdown": json.loads(row["tax_json"]),
        "history": [dict(h) for h in hist_rows],
    }


@app.route("/")
def index():
    return render_template("House_Tax_Citizen_Portal.html")


@app.route("/api/citizen/<pid>", methods=["GET"])
def api_get_citizen(pid):
    with get_db() as conn:
        user_payload = load_citizen_payload(conn, pid.strip().upper())
        if not user_payload:
            return jsonify({"error": "Citizen not found."}), 404
        return jsonify({"user": user_payload})


@app.route("/api/register", methods=["POST"])
def api_register():
    data = request.get_json(force=True)
    owner_name = (data.get("ownerName") or "").strip()
    mobile = (data.get("mobile") or "").strip()
    zone = data.get("zone") or "Zone B"
    category = data.get("category") or "Residential"
    area = int(data.get("area") or 0)
    occupancy = data.get("occupancy") or "Self-Occupied"
    password = data.get("password") or ""

    if not owner_name or len(mobile) != 10 or area < 100 or len(password) < 4:
        return jsonify({"error": "Please complete all fields with valid details."}), 400

    tax_breakdown = calculate_sas_breakdown(area, zone, category, occupancy, False)

    with get_db() as conn:
        while True:
            pid = f"PID-2026-{random.randint(1000, 9999)}"
            if not conn.execute("SELECT 1 FROM citizens WHERE pid = ?", (pid,)).fetchone():
                break

        conn.execute(
            """
            INSERT INTO citizens
            (pid, password_hash, owner_name, mobile, zone, category, area, occupancy, status, tax_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?)
            """,
            (
                pid,
                generate_password_hash(password),
                owner_name,
                mobile,
                zone,
                category,
                area,
                occupancy,
                json.dumps(tax_breakdown),
            ),
        )

    return jsonify({"pid": pid, "taxBreakdown": tax_breakdown}), 201


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(force=True)
    pid = (data.get("pid") or "").strip().upper()
    password = data.get("password") or ""

    with get_db() as conn:
        row = conn.execute("SELECT pid, password_hash FROM citizens WHERE UPPER(pid) = ?", (pid,)).fetchone()
        if not row or not check_password_hash(row["password_hash"], password):
            return jsonify({"error": "Invalid Property ID or Password."}), 401

        user_payload = load_citizen_payload(conn, row["pid"])
        return jsonify({"user": user_payload})


@app.route("/api/pay", methods=["POST"])
def api_pay():
    data = request.get_json(force=True)
    pid = (data.get("pid") or "").strip().upper()
    upi_vpa = (data.get("upiVpa") or "").strip()

    if "@" not in upi_vpa or len(upi_vpa) < 5:
        return jsonify({"error": "Please enter a valid UPI ID (e.g., name@okicici)."}), 400

    with get_db() as conn:
        citizen = load_citizen_payload(conn, pid)
        if not citizen:
            return jsonify({"error": "Property not found."}), 404
        if citizen["status"] == "Paid":
            return jsonify({"error": "Tax already paid for FY 2026-27."}), 400

        amount = int(citizen["taxBreakdown"]["totalPayable"])
        receipt_no = f"RCT-2026-{random.randint(1000, 9999)}"
        txn_id = f"UPI{random.randint(1000000000, 9999999999)}"
        today_str = datetime.now().strftime("%d %b %Y")
        mode = f"UPI ({upi_vpa})"

        conn.execute("UPDATE citizens SET status = 'Paid' WHERE pid = ?", (pid,))
        conn.execute(
            """
            INSERT INTO payments (pid, receipt_no, txn_id, fy, date, mode, amount, status)
            VALUES (?, ?, ?, 'FY 2026-27', ?, ?, ?, 'Paid')
            """,
            (pid, receipt_no, txn_id, today_str, mode, amount),
        )

        updated_user = load_citizen_payload(conn, pid)
        return jsonify({"user": updated_user, "receiptNo": receipt_no, "amount": amount})


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True)
