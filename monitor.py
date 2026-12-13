import argparse
import json
import os
import smtplib
import ssl
import time
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


class MonitorError(Exception):
    pass


def setting(name):
    value = os.getenv(name)
    if not value:
        raise MonitorError(f"Renseigner {name} dans compose.yaml.")
    return value


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


class ENiQ:
    def __init__(self, browser):
        self.browser = browser
        self.context = None
        self.base = setting("ENIQ_URL").rstrip("/")
        url = urlsplit(self.base)
        if url.scheme not in ("http", "https") or not url.hostname or "@" in url.netloc or url.query or url.fragment:
            raise MonitorError("ENIQ_URL doit être l’adresse HTTP ou HTTPS de DOMGenius.")
        self.username = setting("ENIQ_USER")
        self.password = setting("ENIQ_PASSWORD")

    def login(self):
        if self.context:
            self.context.close()
        self.context = self.browser.new_context()
        page = self.context.new_page()
        page.set_default_timeout(30_000)
        try:
            page.goto(self.base + "/Zutrittskontrolle/Start.aspx", wait_until="domcontentloaded")
            if origin(page.url) != origin(self.base) or not urlsplit(page.url).path.lower().endswith("/domlogin.aspx"):
                raise MonitorError("Formulaire ENiQ introuvable. Vérifier l’adresse et l’accès direct à DOMGenius depuis Docker.")
            password = page.locator("input[type=password]:visible")
            password.wait_for()
            form = password.locator("xpath=ancestor::form[1]")
            selector = os.getenv("ENIQ_USER_SELECTOR")
            if selector:
                username = page.locator(selector)
            else:
                username = form.locator("input[autocomplete=username]:visible, input[name*=user i]:not([type=hidden]):visible, input[name*=benutzer i]:not([type=hidden]):visible, input[type=email]:visible")
                if username.count() != 1:
                    username = form.locator("input:not([type]):visible, input[type=text]:visible, input[type=email]:visible")
                if username.count() != 1:
                    raise MonitorError("Champ utilisateur ambigu. Renseigner ENIQ_USER_SELECTOR dans compose.yaml.")
            username.fill(self.username)
            password.fill(self.password)
            selector = os.getenv("ENIQ_SUBMIT_SELECTOR")
            if selector:
                page.locator(selector).click()
            else:
                submit = form.locator("input[type=submit]:visible, button[type=submit]:visible, button:not([type]):visible")
                if submit.count() == 1:
                    submit.click()
                else:
                    password.press("Enter")
            page.wait_for_url(
                lambda address: origin(address) == origin(self.base)
                and urlsplit(address).path.lower().endswith("/zutrittskontrolle/start.aspx"),
                wait_until="domcontentloaded",
            )
        finally:
            page.close()

    def devices(self):
        from playwright.sync_api import Error as BrowserError

        try:
            if self.context:
                data = self.read_devices()
                if data is not None:
                    return data
            self.login()
            data = self.read_devices()
            if data is None:
                raise MonitorError("L’API refuse la nouvelle session ENiQ. Vérifier les droits du compte.")
            return data
        except BrowserError:
            raise MonitorError("Connexion ENiQ incomplète. Vérifier l’accès depuis Docker, le compte et le formulaire.") from None

    def read_devices(self):
        response = self.context.request.get(self.base + "/api/v2/device", max_redirects=0, timeout=30_000)
        try:
            if response.status in (301, 302, 303, 307, 308, 401, 403):
                return None
            if not response.ok:
                raise MonitorError(f"Lecture ENiQ impossible (HTTP {response.status}).")
            if "json" not in response.headers.get("content-type", "").casefold():
                return None
            return response.json()
        finally:
            response.dispose()


def summarize(data, previous):
    rows = data.get("value") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows or data.get("@odata.nextLink"):
        raise MonitorError("La liste ENiQ est vide, paginée ou dans un format inattendu.")
    updated = previous.copy()
    new_alerts = []
    healthy = unknown = 0
    alerts = []
    for row in rows:
        try:
            identifier = row["Oid"]
            level = row["BatteryWarningLevel"]
            name = row["Name"]
            status = row["BatteryStatus"]
            firmware = row["Firmwareversion"]
        except (KeyError, TypeError):
            raise MonitorError("Champs attendus absents dans la liste ENiQ.") from None
        if type(identifier) is not int or type(level) is not int or level < 0:
            raise MonitorError("Identifiant ou niveau de pile invalide.")
        if not isinstance(name, str) or not isinstance(status, str) or not isinstance(firmware, str):
            raise MonitorError("Libellé ou version ENiQ invalide.")
        key = str(identifier)
        if level == 0:
            if status.strip():
                healthy += 1
                updated.pop(key, None)
            else:
                unknown += 1
            continue
        alert = f"{name} — niveau {level} ({status or 'alerte'}) — firmware installé {firmware}"
        alerts.append(alert)
        if level > previous.get(key, 0):
            new_alerts.append(alert)
            updated[key] = level
    return healthy, unknown, alerts, new_alerts, updated


def send_email(site, stamp, alerts):
    message = EmailMessage()
    message["From"] = setting("SMTP_FROM")
    message["To"] = setting("SMTP_TO")
    message["Subject"] = f"{site} — {len(alerts)} alerte(s) de pile ENiQ"
    message.set_content(f"Relevé de l’API ENiQ le {stamp}\n\n" + "\n".join(alerts))
    mode = os.getenv("SMTP_TLS", "starttls")
    host = setting("SMTP_HOST")
    tls = ssl.create_default_context()
    if mode == "tls":
        port = int(os.getenv("SMTP_PORT", "465"))
        client = smtplib.SMTP_SSL(host, port, timeout=20, context=tls)
    elif mode == "starttls":
        port = int(os.getenv("SMTP_PORT", "587"))
        client = smtplib.SMTP(host, port, timeout=20)
    else:
        raise MonitorError("SMTP_TLS doit valoir starttls ou tls.")
    with client:
        if mode == "starttls":
            client.starttls(context=tls)
        if os.getenv("SMTP_USER"):
            client.login(setting("SMTP_USER"), setting("SMTP_PASSWORD"))
        refused = client.send_message(message)
        if refused:
            raise MonitorError("Au moins un destinataire a été refusé par le relais SMTP.")


def process(data, check_only, state_file):
    previous = {}
    if not check_only and state_file.exists():
        previous = json.loads(state_file.read_text())
        if not isinstance(previous, dict) or any(type(level) is not int or level < 1 for level in previous.values()):
            raise MonitorError("Le fichier d’état local est invalide.")
    healthy, unknown, alerts, new_alerts, updated = summarize(data, previous)
    site = os.getenv("ENIQ_SITE", "Site ENiQ")
    stamp = datetime.now(ZoneInfo("Europe/Paris")).isoformat(timespec="seconds")
    print(f"{stamp} | {site} | {healthy} bonnes, {len(alerts)} en alerte, {unknown} sans état.", flush=True)
    if check_only:
        for alert in alerts:
            print(alert, flush=True)
    elif updated != previous:
        if new_alerts:
            send_email(site, stamp, new_alerts)
            print(f"{len(new_alerts)} nouvelle(s) alerte(s) envoyée(s).", flush=True)
        temporary = state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(updated))
        temporary.replace(state_file)


def main():
    parser = argparse.ArgumentParser(description="Surveiller les piles depuis ENiQ AccessManagement.")
    parser.add_argument("--check", action="store_true", help="Lire une fois sans envoyer de courriel ni modifier l’état.")
    parser.add_argument("--json", type=Path, help="Analyser un export JSON local sans connexion ni courriel.")
    args = parser.parse_args()
    state_file = Path("/data/levels.json")
    if args.json:
        process(json.loads(args.json.read_text(encoding="utf-8-sig")), True, state_file)
        return
    from playwright.sync_api import sync_playwright

    interval = int(os.getenv("ENIQ_INTERVAL_MINUTES", "30"))
    if interval < 1:
        raise MonitorError("ENIQ_INTERVAL_MINUTES doit être au moins égal à 1.")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None, timeout=30_000)
        eniq = ENiQ(browser)
        while True:
            try:
                process(eniq.devices(), args.check, state_file)
            except (MonitorError, ValueError, OSError, smtplib.SMTPException) as error:
                message = str(error) if isinstance(error, MonitorError) else type(error).__name__
                print(f"Échec du relevé ou de l’envoi : {message}", flush=True)
                if args.check:
                    raise SystemExit(1) from None
            if args.check:
                break
            time.sleep(interval * 60)
        browser.close()


if __name__ == "__main__":
    try:
        main()
    except MonitorError as error:
        raise SystemExit(str(error)) from None
