"""Egen database for journalen. Ingen kobling til SMT-botens database."""
import logging

from sqlalchemy import String, create_engine, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from jbot.config import DATABASE_URL

log = logging.getLogger("journal")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Setting(Base):
    """Nøkkel/verdi: eier-chat, aktiv journal, planlagte meldinger som er sendt."""
    __tablename__ = "jr_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(512))


def _add_missing_columns() -> None:
    """Enkel migrering: nye kolonner i eksisterende tabeller."""
    insp = inspect(engine)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            col_type = col.type.compile(dialect=engine.dialect)
            if_not = "IF NOT EXISTS " if engine.dialect.name == "postgresql" else ""
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {if_not}{col.name} {col_type}"))
            log.info("La til kolonne %s.%s", table.name, col.name)


def init_db() -> None:
    from jbot import models  # noqa: F401  (registrerer tabellene)
    Base.metadata.create_all(engine)
    _add_missing_columns()


def get_setting(key: str) -> str | None:
    with SessionLocal() as s:
        row = s.get(Setting, key)
        return row.value if row else None


def set_setting(key: str, value: str) -> None:
    with SessionLocal() as s:
        row = s.get(Setting, key)
        if row:
            row.value = value
        else:
            s.add(Setting(key=key, value=value))
        s.commit()


def cas_setting(key: str, old: str | None, new: str) -> bool:
    """Atomisk: sett key til new bare hvis verdien fortsatt er old (None = finnes ikke)."""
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
