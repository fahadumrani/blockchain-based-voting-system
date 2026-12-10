"""Initialize both databases. Safe to run repeatedly (no data deleted)."""
from database import nadra_db, voting_db

# Fake demo citizens (NOT real people). CNICs are random demo numbers.
SAMPLE_CITIZENS = [
    ("35202-0000023-5", "Fahad Umrani", "2000-01-01", "0300-0000034", "NA-254", "PB-13"),
    # Constituencies (owner's order, 2026-11-08): EVERY demo citizen
    # holds BOTH halqas of the demo pair - NA-254 (National Assembly)
    # and PB-13 (Provincial Assembly) - so one citizen can vote in
    # both ballots of a dual-ballot election.
    ("35202-0000011-1", "Muhammad Akram", "1990-04-11", "0300-0000001", "NA-254", "PB-13"),
    ("35202-0000016-2", "Fatima Bibi", "1998-09-03", "0300-0000013", "NA-254", "PB-13"),
    ("35202-0000020-3", "Abdul Rehman", "1985-01-27", "0300-0000014", "NA-254", "PB-13"),
    ("35202-0000033-5", "Sanaullah", "1993-06-15", "0300-0000015", "NA-254", "PB-13"),
    ("35202-0000034-6", "Maryam", "2001-02-19", "0300-0000016", "NA-254", "PB-13"),
    ("35202-0000035-7", "Noor Muhammad", "1979-12-05", "0300-0000017", "NA-254", "PB-13"),
    ("35202-0000036-8", "Gul Bibi", "1996-08-22", "0300-0000018", "NA-254", "PB-13"),
    ("35202-0000037-9", "Abdullah Khan", "1991-03-30", "0300-0000019", "NA-254", "PB-13"),
    ("35202-0000038-0", "Shazia Bibi", "1999-10-08", "0300-0000020", "NA-254", "PB-13"),
    ("35202-0000008-3", "Khair Bakhsh", "1988-05-14", "0300-0000021", "NA-254", "PB-13"),
    ("35202-0000006-5", "Abdul Ghafoor", "1994-07-09", "0300-0000022", "NA-254", "PB-13"),
    ("35202-0000007-6", "Hani", "2002-11-25", "0300-0000023", "NA-254", "PB-13"),
    ("35202-0000039-7", "Mir Wali", "1987-04-17", "0300-0000025", "NA-254", "PB-13"),
    ("35202-0000040-8", "Zubaida Bibi", "1995-01-31", "0300-0000026", "NA-254", "PB-13"),
    ("35202-0000009-9", "Muhammad Aslam", "1992-08-13", "0300-0000027", "NA-254", "PB-13"),
    ("35202-0000024-1", "Ghulam Mustafa", "1988-02-14", "0300-0000029", "NA-254", "PB-13"),
    ("35202-0000025-2", "Sakina Bibi", "1996-11-02", "0300-0000031", "NA-254", "PB-13"),
    ("35202-0000027-3", "Muhammad Ismail", "2001-05-19", "0300-0000032", "NA-254", "PB-13"),
    ("35202-0000028-4", "Noor Khatoon", "1993-08-27", "0300-0000033", "NA-254", "PB-13"),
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
