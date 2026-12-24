#!/usr/bin/env python3
"""Compute the numbers quoted in the README from the CSV files next to this script."""
import csv
from pathlib import Path

HERE = Path(__file__).parent


def rows(name):
    return list(csv.DictReader(open(HERE / name)))


def main():
    notes = rows("notes.csv")
    claims = sum(int(r["claims"]) for r in notes)
    bad = sum(int(r["unsupported"]) for r in notes)
    bad_notes = sum(1 for r in notes if int(r["unsupported"]) > 0)
    print(f"notes: {len(notes)}, claims: {claims}")
    print(f"unsupported claims: {bad} of {claims} ({100 * bad / claims:.1f}%)")
    print(f"notes with at least one unsupported claim: {bad_notes} of {len(notes)} ({100 * bad_notes / len(notes):.0f}%)")
    search = rows("search.csv")
    for col in ("memfacts", "note_based_tool"):
        print(f"search, {col}: {sum(r[col] == 'yes' for r in search)} of {len(search)} questions answered")
    for r in rows("latency.csv"):
        print(f"median delay, {r['writer']}: {r['median_s']} s over {r['notes']} notes")


if __name__ == "__main__":
    main()
