from __future__ import annotations

from sqlalchemy import select

from app.analyzers.api_compat import load_curated_api_changes
from app.db.session import SessionLocal
from app.models.analysis import ApiChange


def seed() -> int:
    """Idempotently seed curated_api_changes.json into the api_changes table."""
    items = load_curated_api_changes()
    inserted = 0
    with SessionLocal() as db:
        for item in items:
            exists = db.scalar(
                select(ApiChange).where(
                    ApiChange.package_name == item.package_name,
                    ApiChange.symbol_path == item.symbol_path,
                    ApiChange.introduced_in_version == item.introduced_in_version,
                )
            )
            if exists is not None:
                continue
            db.add(
                ApiChange(
                    package_name=item.package_name,
                    symbol_path=item.symbol_path,
                    change_type=item.change_type,
                    introduced_in_version=item.introduced_in_version,
                    removed_in_version=item.removed_in_version,
                    replacement_symbol=item.replacement_symbol,
                    details=item.details,
                    source_url=item.source_url,
                )
            )
            inserted += 1
        db.commit()
    return inserted


if __name__ == "__main__":
    count = seed()
    print(f"Seeded {count} curated API change records.")
