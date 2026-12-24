FROM python:3.11-slim

WORKDIR /app

# Kurzer Commit-Hash, von GitHub Actions übergeben (Anzeige auf der Seite „Über“ im Center)
ARG APP_COMMIT=
ENV APP_COMMIT=$APP_COMMIT

# Sicherheitsupdates des Basis-Images einspielen und Systemabhängigkeiten installieren
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libharfbuzz-subset0 \
    libffi-dev \
    shared-mime-info \
    fontconfig \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Abhängigkeiten installieren
COPY requirements.txt .
# pip und setuptools aus dem Basis-Image sind veraltet (CVEs)
RUN pip install --no-cache-dir --upgrade "pip>=26.2.0" "setuptools>=84.1.0" \
    && pip install --no-cache-dir -r requirements.txt

# Anwendungscode kopieren
COPY VERSION .
COPY ./app ./app
COPY alembic.ini .
COPY ./alembic ./alembic
COPY alembic_checkin.ini .
COPY ./alembic_checkin ./alembic_checkin

# Entrypoint kopieren und ausführbar machen
COPY entrypoint.sh .
RUN chmod +x entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["./entrypoint.sh"]