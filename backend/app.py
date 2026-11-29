import csv, html, io, os, random, re, smtplib, sqlite3, threading, time, uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import make_msgid

from cryptography.fernet import Fernet
from flask import Flask, jsonify, request
from flask_mail import Mail, Message

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "sire.db")
KEY_PATH = os.path.join(DATA_DIR, "secret.key")

# App passwords are encrypted with a key generated on first run and kept next to the DB.
if not os.path.exists(KEY_PATH):
    with open(KEY_PATH, "wb") as fh:
        fh.write(Fernet.generate_key())
    os.chmod(KEY_PATH, 0o600)
FERNET = Fernet(open(KEY_PATH, "rb").read())

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
LOCK = threading.Lock()
RUNS = {}  # campaign_id -> live state of the campaign being sent right now
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VAR_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, sender_name TEXT DEFAULT '',
  password_enc BLOB NOT NULL, daily_limit INTEGER DEFAULT 450, created_at REAL);
CREATE TABLE IF NOT EXISTS campaigns(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, account_id INTEGER REFERENCES accounts(id),
  subject TEXT, template TEXT, delay REAL DEFAULT 5, status TEXT DEFAULT 'draft', message TEXT,
  active_seconds REAL DEFAULT 0, created_at REAL, started_at REAL, finished_at REAL);
CREATE TABLE IF NOT EXISTS recipients(
  id INTEGER PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  name TEXT, email TEXT, status TEXT DEFAULT 'pending', error TEXT, sent_at REAL,
  UNIQUE(campaign_id, email));
CREATE TABLE IF NOT EXISTS templates(
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT NOT NULL, description TEXT DEFAULT '',
  subject TEXT DEFAULT '', html TEXT NOT NULL, is_default INTEGER DEFAULT 0, created_at REAL, updated_at REAL);
CREATE INDEX IF NOT EXISTS idx_rec ON recipients(campaign_id, status);
"""


def db():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def q(sql, args=(), one=False):
    with closing(db()) as c:
        rows = c.execute(sql, args).fetchall()
    return (rows[0] if rows else None) if one else rows


def x(sql, args=()):
    with closing(db()) as c:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


with closing(db()) as _c:
    _c.executescript(SCHEMA)
    _c.execute("PRAGMA journal_mode=WAL")
    _have = {r["name"] for r in _c.execute("PRAGMA table_info(campaigns)")}
    for _col, _type in (("cc", "TEXT DEFAULT ''"), ("bcc", "TEXT DEFAULT ''"),
                        ("reply_to", "TEXT DEFAULT ''"), ("template_id", "INTEGER")):
        if _col not in _have:
            _c.execute(f"ALTER TABLE campaigns ADD COLUMN {_col} {_type}")
    _c.commit()
# A restart kills any sending thread, so anything still marked running was interrupted.
x("UPDATE campaigns SET status='paused', message='Interrupted by a restart. Resume to continue.' WHERE status='running'")


# ---------- templates: legacy migration and built-ins ----------

def _mail(heading, paragraphs, button=None):
    body = "".join(f'<p style="margin:0 0 16px">{p}</p>' for p in paragraphs)
    cta = (f'<p style="margin:24px 0"><a href="{button[1]}" style="background:#0f172a;color:#ffffff;padding:12px 22px;'
           f'border-radius:6px;text-decoration:none;display:inline-block">{button[0]}</a></p>') if button else ""
    return ('<div style="background:#f1f5f9;padding:32px 12px;font-family:Arial,Helvetica,sans-serif">'
            '<div style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:8px;padding:32px;color:#1e293b;line-height:1.6;font-size:15px">'
            f'<h2 style="margin:0 0 20px;font-size:22px;color:#0f172a">{heading}</h2>{body}{cta}'
            '<p style="margin:24px 0 0;border-top:1px solid #e2e8f0;padding-top:16px;font-size:12px;color:#64748b">'
            'This message was sent to {{email}}. Reply to this mail if you have any questions.</p></div></div>')


DEFAULT_TEMPLATES = [
    ("welcome", "Welcome", "Greets new members or registrants and points them to a first step.",
     "Welcome aboard, {{first_name}}!",
     _mail("Welcome aboard, {{first_name}}!", [
         "Thank you for joining us. We are glad to have you with us.",
         "Over the next few days we will share everything you need to get started. In the meantime, you can explore what is waiting for you."],
         ("Get started", "https://example.com"))),
    ("thank-you", "Thank you", "Thanks participants after an event and asks for feedback.",
     "Thank you for being part of it",
     _mail("Thank you, {{first_name}}", [
         "Thank you for taking part. Your time and energy are what made it a success.",
         "We would love to hear how it went for you. It takes about two minutes and helps us improve the next one."],
         ("Share your feedback", "https://example.com/feedback"))),
    ("well-get-back", "We'll get back to you", "Confirms a message or application was received and sets expectations.",
     "We've received your message",
     _mail("We've received your message", [
         "Hi {{first_name}}, thank you for reaching out. This is a quick note to confirm that we received your message.",
         "A member of our team will review it and reply within two working days. There is no need to send it again."])),
    ("invitation", "Event invitation", "Invites people to an event with the key details and a confirmation button.",
     "{{first_name}}, you're invited",
     _mail("{{first_name}}, you're invited", [
         "We would like to invite you to our upcoming event. Here are the details:",
         "<b>Date:</b> [add date]<br><b>Time:</b> [add time]<br><b>Venue:</b> [add venue]",
         "Seats are limited, so please confirm early."],
         ("Confirm your seat", "https://example.com/rsvp"))),
]

# Earlier versions stored the HTML on each campaign. Give every such campaign a library template with
# the exact same HTML. The original text stays in campaigns.template untouched, and a backup is taken first.
_legacy = q("SELECT id, name, subject, template FROM campaigns WHERE template_id IS NULL AND TRIM(COALESCE(template, '')) != ''")
if _legacy:
    _bak = DB_PATH + ".before-templates.bak"
    if not os.path.exists(_bak):
        with closing(db()) as _src, closing(sqlite3.connect(_bak)) as _dst:
            _src.backup(_dst)
    _seen, _now = {}, time.time()
    with closing(db()) as _c:
        for _r in _legacy:
            if _r["template"] not in _seen:
                _seen[_r["template"]] = _c.execute(
                    "INSERT INTO templates(name, description, subject, html, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                    (f"{_r['name']} template", f"Imported from the campaign \"{_r['name']}\".", _r["subject"] or "", _r["template"], _now, _now)).lastrowid
            _c.execute("UPDATE campaigns SET template_id=? WHERE id=?", (_seen[_r["template"]], _r["id"]))
        _c.commit()

for _slug, _name, _desc, _subj, _html in DEFAULT_TEMPLATES:
    if not q("SELECT 1 FROM templates WHERE slug=?", (_slug,), True):
        x("INSERT INTO templates(slug, name, description, subject, html, is_default, created_at, updated_at) VALUES(?,?,?,?,?,1,?,?)",
          (_slug, _name, _desc, _subj, _html, time.time(), time.time()))


# ---------- mail helpers ----------

def render(text, ctx, escape=True):
    return VAR_RE.sub(lambda m: (html.escape if escape else str)(ctx.get(m.group(1).lower(), "")), text)


def html_to_text(src):
    src = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", "", src)
    src = re.sub(r"(?is)<a\s[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"\2 (\1)", src)
    src = re.sub(r"(?i)<br\s*/?>|</(p|div|h[1-6]|li|tr)>", "\n", src)
    src = html.unescape(re.sub(r"(?s)<[^>]+>", "", src))
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", src).strip()


def read_recipients(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace")))
    cols = {(c or "").strip().lower(): c for c in (reader.fieldnames or [])}
    if "name" not in cols or "email" not in cols:
        raise ValueError("The CSV needs two columns with the headers: name, email")
    out, seen, skipped = [], set(), 0
    for row in reader:
        name = (row.get(cols["name"]) or "").strip()
        email = (row.get(cols["email"]) or "").strip()
        if not EMAIL_RE.match(email) or email.lower() in seen:
            skipped += 1
            continue
        seen.add(email.lower())
        out.append((name or "there", email))
    if not out:
        raise ValueError("No valid email addresses found in the CSV")
    return out, skipped


def parse_addrs(raw, label, single=False):
    items = [i for i in re.split(r"[;,\s]+", raw or "") if i]
    for i in items:
        if not EMAIL_RE.match(i):
            raise ValueError(f"{label}: '{i}' is not a valid email address")
    if single and len(items) > 1:
        raise ValueError(f"{label} takes a single address")
    return ", ".join(items)


def build_mailer(email, password):
    mini = Flask(f"mailer-{uuid.uuid4().hex}")
    mini.config.update(MAIL_SERVER="smtp.gmail.com", MAIL_PORT=587, MAIL_USE_TLS=True,
                       MAIL_USE_SSL=False, MAIL_USERNAME=email, MAIL_PASSWORD=password)
    return mini, Mail(mini)


def check_login(mini, mail):
    try:
        with mini.app_context(), mail.connect():
            return None
    except smtplib.SMTPAuthenticationError:
        return ("Gmail rejected the login. Use a 16-character app password "
                "(2-Step Verification must be on), not your normal password.")
    except Exception as e:
        return f"Could not connect to Gmail: {e}"


def password_of(a):
    return FERNET.decrypt(a["password_enc"]).decode()


def template_html(c):
    if c["template_id"]:
        t = q("SELECT html FROM templates WHERE id=?", (c["template_id"],), True)
        if t:
            return t["html"]
    return c["template"] or ""  # campaigns from before templates existed


def build_message(c, a, name, email, test=False):
    ctx = {"name": name, "first_name": name.split()[0], "email": email}
    body = render(template_html(c), ctx)
    reply = c["reply_to"] or a["email"]
    # A test goes only to the sender, so CC/BCC contacts aren't copied on it.
    cc = [] if test else [i for i in (c["cc"] or "").split(", ") if i]
    bcc = [] if test else [i for i in (c["bcc"] or "").split(", ") if i]
    msg = Message(
        subject=render(c["subject"], ctx, False),
        sender=(a["sender_name"], a["email"]) if a["sender_name"] else a["email"],
        recipients=[(name, email)], cc=cc, bcc=bcc, body=html_to_text(body), html=body, reply_to=reply,
        extra_headers={"List-Unsubscribe": f"<mailto:{reply}?subject=unsubscribe>"})
    msg.msgId = make_msgid(domain=a["email"].split("@")[1])
    return msg


def sent_last_24h(account_id=None):
    sql = ("SELECT COUNT(*) n FROM recipients r JOIN campaigns c ON c.id=r.campaign_id "
           "WHERE r.status='sent' AND r.sent_at>?")
    args = [time.time() - 86400]
    if account_id:
        sql, args = sql + " AND c.account_id=?", args + [account_id]
    return q(sql, args, True)["n"]


# ---------- worker ----------

def worker(cid, stop):
    run, status, message = RUNS[cid], "done", None
    try:
        c = q("SELECT * FROM campaigns WHERE id=?", (cid,), True)
        a = q("SELECT * FROM accounts WHERE id=?", (c["account_id"],), True)
        mini, mail = build_mailer(a["email"], password_of(a))
        with mini.app_context():
            while not stop.is_set():
                r = q("SELECT * FROM recipients WHERE campaign_id=? AND status='pending' ORDER BY id LIMIT 1", (cid,), True)
                if not r:
                    break
                if sent_last_24h(a["id"]) >= a["daily_limit"]:
                    status, message = "paused", f"Daily limit of {a['daily_limit']} mails reached. Resume tomorrow."
                    break
                run["current"] = r["email"]
                try:
                    with mail.connect() as conn:  # short SMTP session per mail; no stale connections
                        conn.send(build_message(c, a, r["name"], r["email"]))
                    x("UPDATE recipients SET status='sent', sent_at=?, error=NULL WHERE id=?", (time.time(), r["id"]))
                except smtplib.SMTPAuthenticationError:
                    status, message = "paused", "Gmail rejected the app password. Update the sender, then resume."
                    break
                except Exception as e:
                    if "5.4.5" in str(e):
                        status, message = "paused", "Gmail's daily sending limit was reached. Resume tomorrow."
                        break
                    x("UPDATE recipients SET status='failed', error=? WHERE id=?", (str(e)[:200], r["id"]))
                run["done"] += 1
                if q("SELECT 1 FROM recipients WHERE campaign_id=? AND status='pending' LIMIT 1", (cid,), True):
                    stop.wait(c["delay"] + random.uniform(0, c["delay"] * 0.5))  # randomised gap
        if status == "done" and q("SELECT 1 FROM recipients WHERE campaign_id=? AND status='pending' LIMIT 1", (cid,), True):
            status = "paused"
    except Exception as e:
        status, message = "paused", str(e)[:200]
    finally:
        now = time.time()
        x("UPDATE campaigns SET status=?, message=?, active_seconds=active_seconds+?, finished_at=? WHERE id=?",
          (status, message, now - run["started"], now if status == "done" else None, cid))
        RUNS.pop(cid, None)


# ---------- views ----------

def view(c):
    s = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM recipients WHERE campaign_id=? GROUP BY status", (c["id"],))}
    sent, failed, pending = s.get("sent", 0), s.get("failed", 0), s.get("pending", 0)
    run, now, eta = RUNS.get(c["id"]), time.time(), None
    active = c["active_seconds"] + (now - run["started"] if run else 0)
    if run:
        per = (now - run["started"]) / run["done"] if run["done"] else c["delay"] * 1.25 + 1
        eta = round(pending * per)
    acct = q("SELECT email FROM accounts WHERE id=?", (c["account_id"],), True)
    return {"id": c["id"], "name": c["name"], "status": c["status"], "message": c["message"],
            "subject": c["subject"], "delay": c["delay"], "total": sent + failed + pending,
            "sent": sent, "failed": failed, "pending": pending, "active_seconds": round(active),
            "eta_seconds": eta, "current": run["current"] if run else None,
            "created_at": c["created_at"], "finished_at": c["finished_at"],
            "account_email": acct["email"] if acct else None}


def get_campaign(cid):
    return q("SELECT * FROM campaigns WHERE id=?", (cid,), True)


# ---------- sender accounts ----------

@app.get("/api/accounts")
def list_accounts():
    rows = q("SELECT a.id, a.email, a.sender_name, a.daily_limit, "
             "(SELECT COUNT(*) FROM campaigns c WHERE c.account_id=a.id) AS campaigns "
             "FROM accounts a ORDER BY a.id")
    return jsonify([dict(r) for r in rows])


@app.post("/api/accounts")
def save_account():
    d = request.get_json(silent=True) or {}
    email, pw = (d.get("email") or "").strip(), (d.get("password") or "").replace(" ", "")
    if not EMAIL_RE.match(email) or not pw:
        return jsonify(error="Enter the Gmail address and its app password"), 400
    try:
        limit = max(1, int(d.get("daily_limit") or 450))
    except ValueError:
        return jsonify(error="Daily limit must be a number"), 400
    problem = check_login(*build_mailer(email, pw))
    if problem:
        return jsonify(error=problem), 400
    enc, name = FERNET.encrypt(pw.encode()), (d.get("sender_name") or "").strip()
    if q("SELECT 1 FROM accounts WHERE email=?", (email,), True):  # saving again updates the password
        x("UPDATE accounts SET password_enc=?, sender_name=?, daily_limit=? WHERE email=?", (enc, name, limit, email))
    else:
        x("INSERT INTO accounts(email, sender_name, password_enc, daily_limit, created_at) VALUES(?,?,?,?,?)",
          (email, name, enc, limit, time.time()))
    return jsonify(ok=True), 201


@app.patch("/api/accounts/<int:aid>")
def edit_account(aid):
    a = q("SELECT * FROM accounts WHERE id=?", (aid,), True)
    if not a:
        return jsonify(error="Sender not found"), 404
    d = request.get_json(silent=True) or {}
    email = (d.get("email") or a["email"]).strip()
    pw = (d.get("password") or "").replace(" ", "")
    name = (d.get("sender_name", a["sender_name"]) or "").strip()
    try:
        limit = max(1, int(d.get("daily_limit") or a["daily_limit"]))
    except ValueError:
        return jsonify(error="Daily limit must be a number"), 400
    if not EMAIL_RE.match(email):
        return jsonify(error="Enter a valid Gmail address"), 400
    if email != a["email"]:
        if q("SELECT 1 FROM accounts WHERE email=? AND id!=?", (email, aid), True):
            return jsonify(error="Another sender already uses that address"), 409
        if not pw:
            return jsonify(error="Enter the app password for the new address"), 400
    for cid in list(RUNS):
        row = q("SELECT account_id FROM campaigns WHERE id=?", (cid,), True)
        if row and row["account_id"] == aid:
            return jsonify(error="A campaign is sending from this sender. Pause it first."), 409
    enc = a["password_enc"]
    if pw:
        problem = check_login(*build_mailer(email, pw))
        if problem:
            return jsonify(error=problem), 400
        enc = FERNET.encrypt(pw.encode())
    x("UPDATE accounts SET email=?, sender_name=?, password_enc=?, daily_limit=? WHERE id=?", (email, name, enc, limit, aid))
    return jsonify(ok=True)


@app.delete("/api/accounts/<int:aid>")
def delete_account(aid):
    if q("SELECT 1 FROM campaigns WHERE account_id=?", (aid,), True):
        return jsonify(error="This sender is used by a campaign, so it can't be removed"), 409
    x("DELETE FROM accounts WHERE id=?", (aid,))
    return jsonify(ok=True)


# ---------- templates ----------

def template_row(t, with_html=True):
    d = {"id": t["id"], "name": t["name"], "description": t["description"] or "", "subject": t["subject"] or "",
         "is_default": bool(t["is_default"]), "updated_at": t["updated_at"],
         "used_by": q("SELECT COUNT(*) n FROM campaigns WHERE template_id=?", (t["id"],), True)["n"]}
    if with_html:
        d["html"] = t["html"]
    return d


def clean_template(d):
    name, body = (d.get("name") or "").strip(), d.get("html") or ""
    if not name:
        raise ValueError("Give the template a name")
    if not body.strip():
        raise ValueError("The template can't be empty")
    return name, (d.get("description") or "").strip(), (d.get("subject") or "").strip(), body


@app.get("/api/templates")
def list_templates():
    rows = q("SELECT * FROM templates ORDER BY is_default ASC, updated_at DESC")
    return jsonify([template_row(t) for t in rows])


@app.post("/api/templates")
def create_template():
    try:
        name, desc, subject, body = clean_template(request.get_json(silent=True) or {})
    except ValueError as e:
        return jsonify(error=str(e)), 400
    now = time.time()
    tid = x("INSERT INTO templates(name, description, subject, html, created_at, updated_at) VALUES(?,?,?,?,?,?)",
            (name, desc, subject, body, now, now))
    return jsonify(id=tid), 201


@app.get("/api/templates/<int:tid>")
def get_template(tid):
    t = q("SELECT * FROM templates WHERE id=?", (tid,), True)
    return jsonify(template_row(t)) if t else (jsonify(error="Template not found"), 404)


@app.patch("/api/templates/<int:tid>")
def edit_template(tid):
    t = q("SELECT * FROM templates WHERE id=?", (tid,), True)
    if not t:
        return jsonify(error="Template not found"), 404
    if t["is_default"]:
        return jsonify(error="Built-in templates can't be edited. Duplicate it to make your own version."), 403
    try:
        name, desc, subject, body = clean_template(request.get_json(silent=True) or {})
    except ValueError as e:
        return jsonify(error=str(e)), 400
    x("UPDATE templates SET name=?, description=?, subject=?, html=?, updated_at=? WHERE id=?",
      (name, desc, subject, body, time.time(), tid))
    return jsonify(ok=True)


@app.post("/api/templates/<int:tid>/duplicate")
def duplicate_template(tid):
    t = q("SELECT * FROM templates WHERE id=?", (tid,), True)
    if not t:
        return jsonify(error="Template not found"), 404
    now = time.time()
    new = x("INSERT INTO templates(name, description, subject, html, created_at, updated_at) VALUES(?,?,?,?,?,?)",
            (f"Copy of {t['name']}", t["description"], t["subject"], t["html"], now, now))
    return jsonify(id=new), 201


@app.delete("/api/templates/<int:tid>")
def delete_template(tid):
    t = q("SELECT * FROM templates WHERE id=?", (tid,), True)
    if not t:
        return jsonify(error="Template not found"), 404
    if t["is_default"]:
        return jsonify(error="Built-in templates can't be deleted."), 403
    n = q("SELECT COUNT(*) n FROM campaigns WHERE template_id=?", (tid,), True)["n"]
    if n:
        return jsonify(error=f"This template is used by {n} campaign{'s' if n != 1 else ''}. Switch them to another template first."), 409
    x("DELETE FROM templates WHERE id=?", (tid,))
    return jsonify(ok=True)


# ---------- analytics ----------

@app.get("/api/analytics")
def analytics():
    try:
        tz, days = int(request.args.get("tz", 0)), min(max(int(request.args.get("days", 14)), 1), 90)
    except ValueError:
        tz, days = 0, 14
    now = time.time()
    today = datetime.fromtimestamp(now + tz * 60, timezone.utc).date()  # tz = browser offset in minutes east of UTC
    labels = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    out = []
    for a in q("SELECT * FROM accounts ORDER BY id"):
        camps = []
        for c in q("SELECT * FROM campaigns WHERE account_id=? ORDER BY id DESC", (a["id"],)):
            v = view(c)
            span = q("SELECT MIN(sent_at) f, MAX(sent_at) l FROM recipients WHERE campaign_id=? AND status='sent'", (c["id"],), True)
            tried = v["sent"] + v["failed"]
            camps.append({**{k: v[k] for k in ("id", "name", "status", "total", "sent", "failed", "pending", "active_seconds")},
                          "avg_seconds": round(v["active_seconds"] / tried, 1) if tried and v["active_seconds"] else None,
                          "success_rate": round(100 * v["sent"] / tried, 1) if tried else None,
                          "first_sent": span["f"], "last_sent": span["l"]})
        per_day = {r["d"]: r["n"] for r in q(
            "SELECT strftime('%Y-%m-%d', r.sent_at + ?, 'unixepoch') d, COUNT(*) n FROM recipients r "
            "JOIN campaigns c ON c.id=r.campaign_id WHERE c.account_id=? AND r.status='sent' AND r.sent_at>? GROUP BY d",
            (tz * 60, a["id"], now - (days + 1) * 86400))}
        sent, failed = sum(c["sent"] for c in camps), sum(c["failed"] for c in camps)
        out.append({"id": a["id"], "email": a["email"], "sender_name": a["sender_name"], "daily_limit": a["daily_limit"],
                    "sent": sent, "failed": failed, "pending": sum(c["pending"] for c in camps),
                    "success_rate": round(100 * sent / (sent + failed), 1) if sent + failed else None,
                    "sent_24h": sent_last_24h(a["id"]), "campaigns": camps,
                    "daily": [{"date": d, "count": per_day.get(d, 0)} for d in labels]})
    return jsonify(out)


# ---------- campaigns ----------

@app.get("/api/campaigns")
def list_campaigns():
    return jsonify(campaigns=[view(c) for c in q("SELECT * FROM campaigns ORDER BY id DESC")],
                   sent_24h=sent_last_24h())


@app.post("/api/campaigns")
def create_campaign():
    f, upload = request.form, request.files.get("csv")
    name, subject = f.get("name", "").strip(), f.get("subject", "").strip()
    tpl = q("SELECT * FROM templates WHERE id=?", (f.get("template_id") or 0,), True)
    if not (name and subject and tpl and upload and f.get("account_id")):
        return jsonify(error="Name, sender, subject, template and CSV are all required"), 400
    if not q("SELECT 1 FROM accounts WHERE id=?", (f["account_id"],), True):
        return jsonify(error="Choose a sender"), 400
    try:
        delay = min(max(float(f.get("delay") or 5), 2.0), 120.0)
        cc, bcc = parse_addrs(f.get("cc"), "CC"), parse_addrs(f.get("bcc"), "BCC")
        reply = parse_addrs(f.get("reply_to"), "Reply-To", single=True)
        people, skipped = read_recipients(upload.read())
    except ValueError as e:
        return jsonify(error=str(e)), 400
    cid = x("INSERT INTO campaigns(name, account_id, subject, template, template_id, delay, cc, bcc, reply_to, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (name, f["account_id"], subject, tpl["html"], tpl["id"], delay, cc, bcc, reply, time.time()))
    with closing(db()) as c:
        c.executemany("INSERT OR IGNORE INTO recipients(campaign_id, name, email) VALUES(?,?,?)",
                      [(cid, n, e) for n, e in people])
        c.commit()
    return jsonify(id=cid, total=len(people), skipped=skipped), 201


@app.get("/api/campaigns/<int:cid>")
def campaign_detail(cid):
    c = get_campaign(cid)
    if not c:
        return jsonify(error="Campaign not found"), 404
    d = view(c)
    d.update(template=template_html(c), template_id=c["template_id"], account_id=c["account_id"], cc=c["cc"] or "", bcc=c["bcc"] or "", reply_to=c["reply_to"] or "")
    d["failures"] = [dict(r) for r in q("SELECT email, error FROM recipients WHERE campaign_id=? AND status='failed' LIMIT 100", (cid,))]
    d["recent"] = [dict(r) for r in q("SELECT email, sent_at FROM recipients WHERE campaign_id=? AND status='sent' ORDER BY sent_at DESC LIMIT 8", (cid,))]
    return jsonify(d)


@app.patch("/api/campaigns/<int:cid>")
def edit_campaign(cid):
    c = get_campaign(cid)
    if not c:
        return jsonify(error="Campaign not found"), 404
    if cid in RUNS:
        return jsonify(error="Pause the campaign before editing it"), 409
    d = request.get_json(silent=True) or {}
    name, subject = (d.get("name", c["name"]) or "").strip(), (d.get("subject", c["subject"]) or "").strip()
    if not (name and subject):
        return jsonify(error="Name and subject can't be empty"), 400
    try:
        delay = min(max(float(d.get("delay", c["delay"])), 2.0), 120.0)
        aid = int(d.get("account_id", c["account_id"]))
        tid = int(d.get("template_id", c["template_id"]) or 0)
    except (TypeError, ValueError):
        return jsonify(error="Delay must be a number and a sender must be chosen"), 400
    if not q("SELECT 1 FROM accounts WHERE id=?", (aid,), True):
        return jsonify(error="Choose a sender"), 400
    tpl = q("SELECT html FROM templates WHERE id=?", (tid,), True)
    if not tpl:
        return jsonify(error="Choose a template"), 400
    try:
        cc, bcc = parse_addrs(d.get("cc", c["cc"]), "CC"), parse_addrs(d.get("bcc", c["bcc"]), "BCC")
        reply = parse_addrs(d.get("reply_to", c["reply_to"]), "Reply-To", single=True)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    x("UPDATE campaigns SET name=?, account_id=?, subject=?, template=?, template_id=?, delay=?, cc=?, bcc=?, reply_to=? WHERE id=?",
      (name, aid, subject, tpl["html"], tid, delay, cc, bcc, reply, cid))
    return jsonify(ok=True)


@app.post("/api/campaigns/<int:cid>/recipients")
def update_recipients(cid):
    """mode=add keeps everyone and adds new addresses; mode=replace also removes unsent ones missing from the file.
    Contacts already mailed are never removed or re-sent."""
    c = get_campaign(cid)
    if not c:
        return jsonify(error="Campaign not found"), 404
    if cid in RUNS:
        return jsonify(error="Pause the campaign before changing its recipients"), 409
    upload = request.files.get("csv")
    if not upload:
        return jsonify(error="Upload a CSV file"), 400
    try:
        people, skipped = read_recipients(upload.read())
    except ValueError as e:
        return jsonify(error=str(e)), 400
    with closing(db()) as conn:
        have = {r["email"].lower() for r in conn.execute("SELECT email FROM recipients WHERE campaign_id=?", (cid,))}
        new = [(cid, n, e) for n, e in people if e.lower() not in have]
        conn.executemany("INSERT OR IGNORE INTO recipients(campaign_id, name, email) VALUES(?,?,?)", new)
        removed = 0
        if request.form.get("mode") == "replace":
            keep = {e.lower() for _, e in people}
            ids = [(r["id"],) for r in conn.execute("SELECT id, email FROM recipients WHERE campaign_id=? AND status!='sent'", (cid,))
                   if r["email"].lower() not in keep]
            conn.executemany("DELETE FROM recipients WHERE id=?", ids)
            removed = len(ids)
        if new and c["status"] == "done":  # new people to mail, so the campaign is no longer finished
            conn.execute("UPDATE campaigns SET status='paused', finished_at=NULL WHERE id=?", (cid,))
        conn.commit()
    return jsonify(added=len(new), removed=removed, skipped=skipped, existing=len(people) - len(new))


@app.post("/api/campaigns/<int:cid>/start")
def start_campaign(cid):
    c = get_campaign(cid)
    if not c:
        return jsonify(error="Campaign not found"), 404
    a = q("SELECT * FROM accounts WHERE id=?", (c["account_id"],), True)
    with LOCK:
        if RUNS:
            return jsonify(error="Another campaign is sending right now. Pause it first."), 409
        problem = check_login(*build_mailer(a["email"], password_of(a)))
        if problem:
            return jsonify(error=problem), 400
        x("UPDATE recipients SET status='pending', error=NULL WHERE campaign_id=? AND status='failed'", (cid,))  # retry failures
        if not q("SELECT 1 FROM recipients WHERE campaign_id=? AND status='pending' LIMIT 1", (cid,), True):
            return jsonify(error="Nothing left to send"), 400
        now = time.time()
        x("UPDATE campaigns SET status='running', message=NULL, finished_at=NULL WHERE id=?", (cid,))
        stop = threading.Event()
        RUNS[cid] = {"stop": stop, "started": now, "done": 0, "current": None}
        threading.Thread(target=worker, args=(cid, stop), daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/campaigns/<int:cid>/pause")
def pause_campaign(cid):
    if cid in RUNS:
        RUNS[cid]["stop"].set()
    return jsonify(ok=True)


@app.post("/api/campaigns/<int:cid>/test")
def test_campaign(cid):
    c = get_campaign(cid)
    a = c and q("SELECT * FROM accounts WHERE id=?", (c["account_id"],), True)
    if not a:
        return jsonify(error="Campaign not found"), 404
    mini, mail = build_mailer(a["email"], password_of(a))
    try:
        with mini.app_context(), mail.connect() as conn:
            conn.send(build_message(c, a, "Test Participant", a["email"], test=True))
    except Exception as e:
        return jsonify(error=str(e)[:200]), 400
    return jsonify(ok=True, to=a["email"])


@app.delete("/api/campaigns/<int:cid>")
def delete_campaign(cid):
    if cid in RUNS:
        return jsonify(error="Pause the campaign before deleting it"), 409
    x("DELETE FROM campaigns WHERE id=?", (cid,))
    return jsonify(ok=True)


if __name__ == "__main__":
    # Local, non-Docker run. No reloader: it would kill the sending thread on every file save.
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)