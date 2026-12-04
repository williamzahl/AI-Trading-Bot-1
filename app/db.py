"""Databasetilkobling. Bytt database ved aa endre DATABASE_URL, ikke koden."""
import logging

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

log = logging.getLogger("smt-bot")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def _add_missing_columns() -> None:
    """Enkel migrering: legg til nye kolonner i eksisterende tabeller."""
    insp = inspect(engine)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            col_type = col.type.compile(dialect=engine.dialect)
            # IF NOT EXISTS: flere tjenester kan starte samtidig mot samme database
            if_not = "IF NOT EXISTS " if engine.dialect.name == "postgresql" else ""
            try:
                with engine.begin() as conn:
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {if_not}{col.name} {col_type}'))
                log.info("La til kolonne %s.%s", table.name, col.name)
            except Exception as e:  # kolonnen ble lagt til av en annen prosess
                if "duplicate" in str(e).lower() or "already exists" in str(e).lower():
                    log.info("Kolonne %s.%s fantes allerede", table.name, col.name)
                else:
                    raise


def init_db() -> None:
    from app import models  # noqa: F401  (registrerer tabellene)
    Base.metadata.create_all(engine)
    _add_missing_columns()


def get_setting(key: str) -> str | None:
    from app.models import Setting
    with SessionLocal() as s:
        row = s.get(Setting, key)
        return row.value if row else None


def set_setting(key: str, value: str) -> None:
    from app.models import Setting
    with SessionLocal() as s:
        row = s.get(Setting, key)
        if row:
            row.value = value
        else:
            s.add(Setting(key=key, value=value))
        s.commit()


def cas_setting(key: str, old: str | None, new: str) -> bool:
    """Atomisk: sett key til new bare hvis verdien fortsatt er old (None = finnes ikke).
    Trygt når Render kjører flere prosesser samtidig: bare én vinner overgangen."""
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError
    from app.models import Setting
    with SessionLocal() as s:
        if old is None:
            s.add(Setting(key=key, value=new))
            try:
                s.commit()
                return True
            except IntegrityError:
                s.rollback()
                return False
        res = s.execute(update(Setting).where(Setting.key == key, Setting.value == old).values(value=new))
        s.commit()
        return res.rowcount == 1


def update_setting(key: str, fn, tries: int = 8) -> str | None:
    """Les-endre-skriv uten å miste andre prosessers endringer (prøver igjen ved kollisjon)."""
    for _ in range(tries):
        old = get_setting(key)
        new = fn(old)
        if new is None or cas_setting(key, old, new):
            return new
    return None
