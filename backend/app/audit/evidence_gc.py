"""Remove orphaned evidence files by hand or from cron: python -m app.audit.evidence_gc [--dry-run] [--min-age-hours N]."""

import argparse
import logging

from app.audit.evidence import GC_MAX_REMOVED_FRACTION, GC_MIN_AGE_SECONDS, gc_evidence_storage
from app.db import registry  # noqa: F401 - every table mapped before the first query
from app.db.session import SessionLocal


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="list what would be removed without deleting")
    parser.add_argument("--force", action="store_true", help="delete even if most stored files look orphaned (normally a sign of the wrong database)")
    parser.add_argument("--min-age-hours", type=float, default=GC_MIN_AGE_SECONDS / 3600, help="only touch files older than this (default 24)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")  # so a skipped run explains itself
    with SessionLocal() as db:
        keys = gc_evidence_storage(db, dry_run=args.dry_run, min_age_seconds=args.min_age_hours * 3600, max_fraction=None if args.force else GC_MAX_REMOVED_FRACTION)
    print(f"{'Would remove' if args.dry_run else 'Removed'} {len(keys)} orphaned evidence file(s)")
    for key in keys:
        print(f"  {key}")


if __name__ == "__main__":
    main()
