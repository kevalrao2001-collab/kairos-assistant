import os
import smtplib
from email.mime.text import MIMEText
from dotenv import load_dotenv
load_dotenv()


def send_email(subject, body, to_addr=None):
    sender   = os.getenv("GMAIL_USER", "").strip()
    password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    to_addr  = (to_addr or os.getenv("GMAIL_TO") or sender).strip()

    if not sender or not password:
        return False, "Gmail credentials missing in .env"

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_addr

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as s:
            s.login(sender, password)
            s.sendmail(sender, [to_addr], msg.as_string())
        return True, f"Email sent to {to_addr}"
    except Exception as e:
        return False, f"Gmail error: {e}"