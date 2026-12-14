"""Apply migrations, run before the API starts.

A database that a newer version has changed is left as it is, and this version
runs on it: that is how a failed update goes back to the version before. So a
migration must leave the previous release working: add first, and remove or
rename in a later release. .github/older-version.sh checks it before every
release.
"""

import logging
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url

from app.config import settings

API_DIR = Path(__file__).resolve().parents[1]


def newer_revision(config: Config, url: str) -> str | None:
    """The database's revision, if it comes after everything this build knows.

    Revisions are named 0007_what_it_does, so their order is in the name.
    """
    path = make_url(url).database
    if not path or not Path(path).exists():
        return None
    con = sqlite3.connect(path)
    try:
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.OperationalError:  # no such table: never migrated
        return None
    finally:
        con.close()
    head = ScriptDirectory.from_config(config).get_current_head()
    if row and row[0][:4].isdigit() and row[0][:4] > head[:4]:
        return row[0]
    return None


def main() -> None:
    config = Config(str(API_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(API_DIR / "alembic"))
    newer = newer_revision(config, settings.database_url)
    if newer:
        logging.basicConfig(level=logging.INFO)
        logging.getLogger("tbr").warning(
            "a newer version has changed this database (%s); running on it as it is", newer
        )
        return
    command.upgrade(config, "head")


if __name__ == "__main__":
    main()
