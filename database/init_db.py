"""Initialize both databases. Safe to run repeatedly (no data deleted)."""
from database import nadra_db, voting_db

# Fake demo citizens (NOT real people). CNICs are random demo numbers.
SAMPLE_CITIZENS = [
    ("54401-5555555-5", "Fahad Umrani", "2000-01-01", "0319-2606424", "NA-254", "PB-13"),
    # Balochistan demo citizens (set 2026-10-31 at Fahad's request):
    # National Assembly halqas NA-251..NA-266, Provincial Assembly
    # halqas PB-1..PB-51. CNICs are fake demo numbers (5 = Balochistan).
    ("54401-1111111-1", "Muhammad Akram", "1990-04-11", "0300-1111111", "NA-262", ""),
    ("54401-2222222-2", "Fatima Bibi", "1998-09-03", "0301-2222222", "NA-262", ""),
    ("54401-3333333-3", "Abdul Rehman", "1985-01-27", "0302-3333333", "NA-262", ""),
    ("54402-4444444-5", "Sanaullah", "1993-06-15", "0303-4444444", "NA-263", ""),
    ("54402-5555555-6", "Maryam", "2001-02-19", "0304-5555555", "NA-263", ""),
    ("54501-6666666-7", "Noor Muhammad", "1979-12-05", "0305-6666666", "NA-265", ""),
    ("54501-7777777-8", "Gul Bibi", "1996-08-22", "0306-7777777", "NA-265", ""),
    ("54601-8888888-9", "Abdullah Khan", "1991-03-30", "0307-8888888", "NA-266", ""),
    ("54601-9999999-0", "Shazia Bibi", "1999-10-08", "0308-9999999", "NA-266", ""),
    ("53501-1212121-3", "Khair Bakhsh", "1988-05-14", "0309-1212121", "NA-256", ""),
    ("52101-3434343-5", "Abdul Ghafoor", "1994-07-09", "0310-3434343", "PB-24", ""),
    ("52101-4545454-6", "Hani", "2002-11-25", "0311-4545454", "PB-24", ""),
    ("54602-5656565-7", "Mir Wali", "1987-04-17", "0312-5656565", "PB-51", ""),
    ("54602-6767676-8", "Zubaida Bibi", "1995-01-31", "0313-6767676", "PB-51", ""),
    ("53502-7878787-9", "Muhammad Aslam", "1992-08-13", "0314-7878787", "PB-18", ""),
    ("54401-8989898-1", "Ahmed Jan", "2012-06-20", "0315-8989898", "NA-262", ""),
    ("54401-6123456-1", "Ghulam Mustafa", "1988-02-14", "0316-2541111", "NA-254", "PB-13"),
    ("54401-6234567-2", "Sakina Bibi", "1996-11-02", "0317-2542222", "NA-254", "PB-13"),
    ("54401-6345678-3", "Muhammad Ismail", "2001-05-19", "0318-2543333", "NA-254", "PB-13"),
    ("54401-6456789-4", "Noor Khatoon", "1993-08-27", "0319-2544444", "NA-254", "PB-13"),
]

# NOTE: local test elections are NOT seeded (removed 2026-10-30).
# Elections are created only from the Admin app. The NADRA sample
# citizens above are still seeded when the NADRA table is empty.

def init_all() -> None:
    nadra_db.init_db()
    # NADRA citizens photo column for databases created before photos
    # existed (idempotent; also ensured at runtime by get_citizen).
    nadra_db.ensure_photo_column()
    voting_db.init_db()
    # All voting.db migrations (columns, table rebuilds, append-only
    # triggers, candidates.add_tx_hash) live in ONE place now:
    # voting_db.migrate(), which init_db() already ran. (Audit L5.)
    _migrate_voter_hashes_to_hmac()

    # Seed NADRA sample citizens only if the table is empty.
    if not nadra_db.get_all_citizens():
        for cnic, name, dob, mobile, constituency, prov in SAMPLE_CITIZENS:
            nadra_db.add_citizen(cnic, name, dob, mobile, constituency, prov)



def _migrate_voter_hashes_to_hmac() -> None:
    """H6 migration: voter rows created before the keyed hash store
    UNSALTED SHA-256 CNIC hashes. Rebuild them to the keyed HMAC via
    the NADRA citizens (the only place raw CNICs exist). Idempotent:
    once migrated, the old hashes no longer match any row."""
    import hashlib
    mapping = {}
    for citizen in nadra_db.get_all_citizens():
        old = hashlib.sha256(
            citizen["cnic"].encode("utf-8")).hexdigest()
        new = nadra_db.hash_cnic(citizen["cnic"])
        if old != new:
            mapping[old] = new
    if not mapping:
        return
    with voting_db.get_connection() as conn:
        for old, new in mapping.items():
            conn.execute(
                "UPDATE voters SET cnic_hash=? WHERE cnic_hash=?",
                (new, old))
            conn.execute(
                "UPDATE login_attempts SET cnic_hash=?"
                " WHERE cnic_hash=?", (new, old))
        conn.commit()


if __name__ == "__main__":
    init_all()
    print("Databases initialized in the data/ folder.")
    print(f"  NADRA : {len(nadra_db.get_all_citizens())} citizens")
    print(f"  Voting: {len(voting_db.get_elections())} elections")
