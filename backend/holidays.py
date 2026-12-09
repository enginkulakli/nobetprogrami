"""Türkiye resmi tatilleri (tam gün = 8 saat ve yarım gün arefeler = 4 saat, 2024–2035)."""
from datetime import date, timedelta
from typing import Dict, List

FIXED_FULL = [
    ("01-01", "Yılbaşı"),
    ("04-23", "Ulusal Egemenlik ve Çocuk Bayramı"),
    ("05-01", "Emek ve Dayanışma Günü"),
    ("05-19", "Atatürk'ü Anma, Gençlik ve Spor Bayramı"),
    ("07-15", "Demokrasi ve Milli Birlik Günü"),
    ("08-30", "Zafer Bayramı"),
    ("10-29", "Cumhuriyet Bayramı"),
]

# 2429 sayılı Kanun gereği yarım gün (13:00 sonrası = 4 saat) resmi tatil
FIXED_HALF = [
    ("10-28", "Cumhuriyet Bayramı Arefesi (Yarım Gün)"),
]

# Diyanet takvimine göre Ramazan (3 gün) ve Kurban (4 gün) Bayramı tarihleri.
# Her bayramın 1. gününden bir gün öncesi otomatik olarak yarım gün (4 saat) Arefe eklenir.
RELIGIOUS: Dict[int, List[tuple]] = {
    2024: [
        ("04-10", "Ramazan Bayramı 1. Gün"), ("04-11", "Ramazan Bayramı 2. Gün"), ("04-12", "Ramazan Bayramı 3. Gün"),
        ("06-16", "Kurban Bayramı 1. Gün"), ("06-17", "Kurban Bayramı 2. Gün"), ("06-18", "Kurban Bayramı 3. Gün"), ("06-19", "Kurban Bayramı 4. Gün"),
    ],
    2025: [
        ("03-30", "Ramazan Bayramı 1. Gün"), ("03-31", "Ramazan Bayramı 2. Gün"), ("04-01", "Ramazan Bayramı 3. Gün"),
        ("06-06", "Kurban Bayramı 1. Gün"), ("06-07", "Kurban Bayramı 2. Gün"), ("06-08", "Kurban Bayramı 3. Gün"), ("06-09", "Kurban Bayramı 4. Gün"),
    ],
    2026: [
        ("03-20", "Ramazan Bayramı 1. Gün"), ("03-21", "Ramazan Bayramı 2. Gün"), ("03-22", "Ramazan Bayramı 3. Gün"),
        ("05-27", "Kurban Bayramı 1. Gün"), ("05-28", "Kurban Bayramı 2. Gün"), ("05-29", "Kurban Bayramı 3. Gün"), ("05-30", "Kurban Bayramı 4. Gün"),
    ],
    2027: [
        ("03-09", "Ramazan Bayramı 1. Gün"), ("03-10", "Ramazan Bayramı 2. Gün"), ("03-11", "Ramazan Bayramı 3. Gün"),
        ("05-16", "Kurban Bayramı 1. Gün"), ("05-17", "Kurban Bayramı 2. Gün"), ("05-18", "Kurban Bayramı 3. Gün"), ("05-19", "Kurban Bayramı 4. Gün"),
    ],
    2028: [
        ("02-26", "Ramazan Bayramı 1. Gün"), ("02-27", "Ramazan Bayramı 2. Gün"), ("02-28", "Ramazan Bayramı 3. Gün"),
        ("05-05", "Kurban Bayramı 1. Gün"), ("05-06", "Kurban Bayramı 2. Gün"), ("05-07", "Kurban Bayramı 3. Gün"), ("05-08", "Kurban Bayramı 4. Gün"),
    ],
    2029: [
        ("02-14", "Ramazan Bayramı 1. Gün"), ("02-15", "Ramazan Bayramı 2. Gün"), ("02-16", "Ramazan Bayramı 3. Gün"),
        ("04-24", "Kurban Bayramı 1. Gün"), ("04-25", "Kurban Bayramı 2. Gün"), ("04-26", "Kurban Bayramı 3. Gün"), ("04-27", "Kurban Bayramı 4. Gün"),
    ],
    2030: [
        ("02-04", "Ramazan Bayramı 1. Gün"), ("02-05", "Ramazan Bayramı 2. Gün"), ("02-06", "Ramazan Bayramı 3. Gün"),
        ("04-13", "Kurban Bayramı 1. Gün"), ("04-14", "Kurban Bayramı 2. Gün"), ("04-15", "Kurban Bayramı 3. Gün"), ("04-16", "Kurban Bayramı 4. Gün"),
    ],
    2031: [
        ("01-24", "Ramazan Bayramı 1. Gün"), ("01-25", "Ramazan Bayramı 2. Gün"), ("01-26", "Ramazan Bayramı 3. Gün"),
        ("04-02", "Kurban Bayramı 1. Gün"), ("04-03", "Kurban Bayramı 2. Gün"), ("04-04", "Kurban Bayramı 3. Gün"), ("04-05", "Kurban Bayramı 4. Gün"),
    ],
    2032: [
        ("01-14", "Ramazan Bayramı 1. Gün"), ("01-15", "Ramazan Bayramı 2. Gün"), ("01-16", "Ramazan Bayramı 3. Gün"),
        ("03-22", "Kurban Bayramı 1. Gün"), ("03-23", "Kurban Bayramı 2. Gün"), ("03-24", "Kurban Bayramı 3. Gün"), ("03-25", "Kurban Bayramı 4. Gün"),
    ],
    2033: [
        ("01-02", "Ramazan Bayramı 1. Gün"), ("01-03", "Ramazan Bayramı 2. Gün"), ("01-04", "Ramazan Bayramı 3. Gün"),
        ("03-11", "Kurban Bayramı 1. Gün"), ("03-12", "Kurban Bayramı 2. Gün"), ("03-13", "Kurban Bayramı 3. Gün"), ("03-14", "Kurban Bayramı 4. Gün"),
        ("12-23", "Ramazan Bayramı 1. Gün"), ("12-24", "Ramazan Bayramı 2. Gün"), ("12-25", "Ramazan Bayramı 3. Gün"),
    ],
    2034: [
        ("03-01", "Kurban Bayramı 1. Gün"), ("03-02", "Kurban Bayramı 2. Gün"), ("03-03", "Kurban Bayramı 3. Gün"), ("03-04", "Kurban Bayramı 4. Gün"),
        ("12-12", "Ramazan Bayramı 1. Gün"), ("12-13", "Ramazan Bayramı 2. Gün"), ("12-14", "Ramazan Bayramı 3. Gün"),
    ],
    2035: [
        ("02-18", "Kurban Bayramı 1. Gün"), ("02-19", "Kurban Bayramı 2. Gün"), ("02-20", "Kurban Bayramı 3. Gün"), ("02-21", "Kurban Bayramı 4. Gün"),
        ("12-01", "Ramazan Bayramı 1. Gün"), ("12-02", "Ramazan Bayramı 2. Gün"), ("12-03", "Ramazan Bayramı 3. Gün"),
    ],
}


def official_holidays(yil: int) -> List[dict]:
    by_date: Dict[str, dict] = {}

    for md, ad in FIXED_HALF:
        t = f"{yil}-{md}"
        by_date[t] = {"tarih": t, "ad": ad, "kaynak": "resmi", "yarim_gun": True, "saat": 4}

    for md, ad in FIXED_FULL:
        t = f"{yil}-{md}"
        by_date[t] = {"tarih": t, "ad": ad, "kaynak": "resmi", "yarim_gun": False, "saat": 8}

    for md, ad in RELIGIOUS.get(yil, []):
        t = f"{yil}-{md}"
        by_date[t] = {"tarih": t, "ad": ad, "kaynak": "resmi", "yarim_gun": False, "saat": 8}
        if "1. Gün" in ad:
            arefe = date.fromisoformat(t) - timedelta(days=1)
            if arefe.year == yil:
                a_iso = arefe.isoformat()
                arefe_ad = ad.replace("1. Gün", "Arefesi (Yarım Gün)")
                # Tam gün resmi tatille çakışıyorsa tam gün korunur (mükerrer düşüm olmaz)
                if a_iso not in by_date or by_date[a_iso]["saat"] < 8:
                    by_date[a_iso] = {"tarih": a_iso, "ad": arefe_ad, "kaynak": "resmi", "yarim_gun": True, "saat": 4}

    # Yılbaşına (1 Ocak) denk gelen ertesi yılın dini bayram arefesi (31 Aralık)
    for md, ad in RELIGIOUS.get(yil + 1, []):
        if "1. Gün" in ad and md == "01-01":
            a_iso = f"{yil}-12-31"
            if a_iso not in by_date:
                by_date[a_iso] = {
                    "tarih": a_iso,
                    "ad": ad.replace("1. Gün", "Arefesi (Yarım Gün)"),
                    "kaynak": "resmi",
                    "yarim_gun": True,
                    "saat": 4,
                }

    return sorted(by_date.values(), key=lambda h: h["tarih"])
