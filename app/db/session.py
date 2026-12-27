from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import dbSettings

# pool_pre_ping/pool_recycle verhindern "MySQL server has gone away" nach längerer Inaktivität
# Größe: mindestens 2 * GLEICHZEITIG aus app/core/auslastung.py, sonst kann die API unter Last stehen bleiben.
# MariaDB erlaubt standardmäßig 151 Verbindungen
engine = create_engine(dbSettings.mysql_constring, pool_pre_ping=True, pool_recycle=3600,
                       pool_size=30, max_overflow=35, pool_timeout=10)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

