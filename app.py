import os
import random
import sqlite3
from datetime import datetime
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "house_tax.db")

app = Flask(__name__)


# ==================== DATABASE HELPERS ====================
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS citizens (
                pid TEXT PRIMARY KEY,
                owner_name TEXT NOT NULL,
                mobile TEXT NOT NULL,
                zone TEXT NOT NULL,
                category TEXT NOT NULL,
                area REAL NOT NULL,
                occupancy TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                has_arrears INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                receipt_no TEXT UNIQUE NOT NULL,
                txn_id TEXT NOT NULL,
                pid TEXT NOT NULL,
                fy TEXT NOT NULL,
                payment_date TEXT NOT NULL,
                mode TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'Paid',
                FOREIGN KEY (pid) REFERENCES citizens (pid) ON DELETE CASCADE
            );
            """
        )

        # Seed demo citizen account (PID-2026-1001 / pass123) if not present
        existing = conn.execute(
            "SELECT pid FROM citizens WHERE pid = ?", ("PID-2026-1001",)
        ).fetchone()

        if not existing:
            conn.execute(
                """
                INSERT INTO citizens (
                    pid, owner_name, mobile, zone, category, area,
                    occupancy, password_hash, status, has_arrears, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "PID-2026-1001",
                    "Ramesh Kumar Sharma",
                    "9876543210",
                    "Zone B",
                    "Residential",
                    1450,
                    "Self-Occupied",
                    generate_password_hash("pass123"),
                    "Pending",
                    0,
                    "2025-04-01",
                ),
            )

            # Seed one historical payment for FY 2025-26
            conn.execute(
                """
                INSERT INTO payments (
                    receipt_no, txn_id, pid, fy, payment_date, mode, amount, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "RCT-2025-8841",
                    "UPI3918274650",
                    "PID-2026-1001",
                    "FY 2025-26",
                    "14 May 2025",
                    "UPI (ramesh@okicici)",
                    4408,
                    "Paid",
                ),
            )


# ==================== TAX CALCULATION LOGIC ====================
def calculate_sas_breakdown(area, zone, category, occupancy, has_arrears=False):
    zone_rates = {
        "Zone A": 4.5,
        "Zone B": 3.2,
        "Zone C": 2.1,
    }
    category_multipliers = {
        "Residential": 1.0,
        "Commercial": 2.2,
        "Mixed-Use": 1.6,
    }
    occupancy_multipliers = {
        "Self-Occupied": 1.0,
        "Rented": 1.4,
    }

    rate = zone_rates.get(zone, 3.2)
    cat_mult = category_multipliers.get(category, 1.0)
    occ_mult = occupancy_multipliers.get(occupancy, 1.0)
    combined_mult = round(cat_mult * occ_mult, 4)

    base_tax = round(float(area) * rate * combined_mult)
    adjustment = round(base_tax * 0.08) if has_arrears else -round(base_tax * 0.05)
    total_payable = max(500, base_tax + adjustment)

    return {
        "rate": rate,
        "combinedMult": combined_mult,
        "baseTax": base_tax,
        "adjustment": adjustment,
        "isArrear": bool(has_arrears),
        "totalPayable": total_payable,
    }


def serialize_citizen(conn, citizen_row):
    pid = citizen_row["pid"]
    payment_rows = conn.execute(
        """
        SELECT receipt_no, txn_id, fy, payment_date, mode, amount, status
        FROM payments
        WHERE pid = ?
        ORDER BY id DESC
        """,
        (pid,),
    ).fetchall()

    history = [
        {
            "receiptNo": p["receipt_no"],
            "txnId": p["txn_id"],
            "fy": p["fy"],
            "date": p["payment_date"],
            "mode": p["mode"],
            "amount": p["amount"],
            "status": p["status"],
        }
        for p in payment_rows
    ]

    tax_breakdown = calculate_sas_breakdown(
        citizen_row["area"],
        citizen_row["zone"],
        citizen_row["category"],
        citizen_row["occupancy"],
        bool(citizen_row["has_arrears"]),
    )

    return {
        "pid": pid,
        "ownerName": citizen_row["owner_name"],
        "mobile": citizen_row["mobile"],
        "zone": citizen_row["zone"],
        "category": citizen_row["category"],
        "area": citizen_row["area"],
        "occupancy": citizen_row["occupancy"],
        "status": citizen_row["status"],
        "taxBreakdown": tax_breakdown,
        "history": history,
    }


def generate_next_pid(conn):
    rows = conn.execute("SELECT pid FROM citizens").fetchall()
    max_num = 1001
    for r in rows:
        parts = r["pid"].split("-")
        if len(parts) == 3 and parts[2].isdigit():
            max_num = max(max_num, int(parts[2]))
    return f"PID-2026-{max_num + 1}"


# ==================== FRONTEND ROUTE ====================
@app.route("/")
def serve_portal():
    return send_from_directory(BASE_DIR, "House_Tax_Citizen_Portal.html")


# ==================== API ENDPOINTS ====================
@app.route("/api/register", methods=["POST"])
def register_citizen():
    data = request.get_json(silent=True) or {}

    owner_name = str(data.get("ownerName", "")).strip()
    mobile = str(data.get("mobile", "")).strip()
    zone = str(data.get("zone", "Zone B")).strip()
    category = str(data.get("category", "Residential")).strip()
    occupancy = str(data.get("occupancy", "Self-Occupied")).strip()
    password = str(data.get("password", ""))

    try:
        area = float(data.get("area", 0))
    except (TypeError, ValueError):
        area = 0

    if not owner_name:
        return jsonify({"error": "Owner full name is required."}), 400
    if not (mobile.isdigit() and len(mobile) == 10):
        return jsonify({"error": "Please enter a valid 10-digit mobile number."}), 400
    if area < 100 or area > 100000:
        return jsonify({"error": "Built-up area must be between 100 and 100,000 sq. ft."}), 400
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters long."}), 400

    with get_db() as conn:
        pid = generate_next_pid(conn)
        conn.execute(
            """
            INSERT INTO citizens (
                pid, owner_name, mobile, zone, category, area,
                occupancy, password_hash, status, has_arrears, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending', 0, ?)
            """,
            (
                pid,
                owner_name,
                mobile,
                zone,
                category,
                area,
                occupancy,
                generate_password_hash(password),
                datetime.now().strftime("%Y-%m-%d"),
            ),
        )

    tax_breakdown = calculate_sas_breakdown(area, zone, category, occupancy, False)
    return jsonify({"pid": pid, "taxBreakdown": tax_breakdown}), 201


@app.route("/api/login", methods=["POST"])
def login_citizen():
    data = request.get_json(silent=True) or {}
    pid = str(data.get("pid", "")).strip().upper()
    password = str(data.get("password", ""))

    if not pid or not password:
        return jsonify({"error": "Property ID and password are required."}), 400

    with get_db() as conn:
        citizen = conn.execute(
            "SELECT * FROM citizens WHERE pid = ?", (pid,)
        ).fetchone()

        if not citizen or not check_password_hash(citizen["password_hash"], password):
            return jsonify({"error": "Invalid Property ID or Password."}), 401

        return jsonify({"user": serialize_citizen(conn, citizen)}), 200


@app.route("/api/citizen/<pid>", methods=["GET"])
def get_citizen(pid):
    clean_pid = pid.strip().upper()
    with get_db() as conn:
        citizen = conn.execute(
            "SELECT * FROM citizens WHERE pid = ?", (clean_pid,)
        ).fetchone()

        if not citizen:
            return jsonify({"error": "Citizen record not found."}), 404

        return jsonify({"user": serialize_citizen(conn, citizen)}), 200


@app.route("/api/pay", methods=["POST"])
def process_payment():
    data = request.get_json(silent=True) or {}
    pid = str(data.get("pid", "")).strip().upper()
    upi_vpa = str(data.get("upiVpa", "")).strip()

    if not pid:
        return jsonify({"error": "Property ID is required."}), 400
    if "@" not in upi_vpa or len(upi_vpa) < 5:
        return jsonify({"error": "Please provide a valid UPI ID (VPA)."}), 400

    with get_db() as conn:
        citizen = conn.execute(
            "SELECT * FROM citizens WHERE pid = ?", (pid,)
        ).fetchone()

        if not citizen:
            return jsonify({"error": "Property ID not found."}), 404

        if citizen["status"] == "Paid":
            return jsonify({"error": "Tax for FY 2026-27 is already paid."}), 400

        tax_breakdown = calculate_sas_breakdown(
            citizen["area"],
            citizen["zone"],
            citizen["category"],
            citizen["occupancy"],
            bool(citizen["has_arrears"]),
        )
        amount = tax_breakdown["totalPayable"]

        receipt_no = f"RCT-2026-{random.randint(1000, 9999)}"
        while conn.execute(
            "SELECT 1 FROM payments WHERE receipt_no = ?", (receipt_no,)
        ).fetchone():
            receipt_no = f"RCT-2026-{random.randint(1000, 9999)}"

        txn_id = f"UPI{random.randint(1000000000, 9999999999)}"
        payment_date = datetime.now().strftime("%d %b %Y")

        conn.execute(
            """
            INSERT INTO payments (
                receipt_no, txn_id, pid, fy, payment_date, mode, amount, status
            ) VALUES (?, ?, ?, 'FY 2026-27', ?, ?, ?, 'Paid')
            """,
            (receipt_no, txn_id, pid, payment_date, f"UPI ({upi_vpa})", amount),
        )

        conn.execute(
            "UPDATE citizens SET status = 'Paid', has_arrears = 0 WHERE pid = ?",
            (pid,),
        )

        updated_citizen = conn.execute(
            "SELECT * FROM citizens WHERE pid = ?", (pid,)
        ).fetchone()

        return jsonify(
            {
                "receiptNo": receipt_no,
                "txnId": txn_id,
                "amount": amount,
                "user": serialize_citizen(conn, updated_citizen),
            }
        ), 200


if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)
