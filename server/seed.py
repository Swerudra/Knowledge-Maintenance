"""Demo data: users, articles (some outdated/contradictory), tickets and failed searches."""
import random
from . import db

DEMO_PASSWORD = "Passw0rd!demo"   # demo-only credential for seeded users

USERS = [
    ("agent1", "Asha Support (Support Agent)", "support_agent"),
    ("manager1", "Mohan Manager (Support Manager)", "manager"),
    ("sme1", "Sara SME (Subject Expert)", "sme"),
    ("admin", "Admin User", "admin"),
]

# (title, category, reviewed_days_ago, body)
ARTICLES = [
    ("Refund Policy", "Billing", 400, """# Refund Policy
Customers can request a refund within 14 days of purchase.
## Process
- Verify the order in the billing console.
- Issue the refund to the original payment method.
- Refunds take 5-7 business days to appear.
## Exceptions
Gift cards are not refundable."""),
    ("Billing FAQ", "Billing", 60, """# Billing FAQ
## When do I get charged?
Subscriptions renew on the same date each month.
## Can I get my money back?
Refunds are available within 30 days of purchase for all plans.
## Where do I find invoices?
Invoices are listed under Account > Billing."""),
    ("Password Reset Procedure", "Account", 300, """# Password Reset Procedure
1. Ask the customer to open the login page and click "Forgot password".
2. The reset link expires after 24 hours.
3. If the customer cannot receive the email, verify their identity using security questions.
4. Send the reset link manually from the admin console."""),
    ("Two-Factor Authentication Setup", "Account", 50, """# Two-Factor Authentication Setup
Customers can enable two-factor authentication under Account > Security.
Supported methods: authenticator app and SMS.
Backup codes should be stored safely by the customer."""),
    ("Shipping Times and Tracking", "Orders", 250, """# Shipping Times and Tracking
Standard shipping takes 5-7 business days.
Express shipping takes 2 business days.
Tracking numbers are emailed once the parcel leaves the warehouse.
Orders ship from our central warehouse only."""),
    ("Escalation Policy", "Support Process", 140, """# Escalation Policy
Priority 1 tickets must receive a first response within 4 hours.
Priority 2 tickets must receive a first response within 24 hours.
Escalate to the on-call manager when a customer reports data loss."""),
    ("SLA Overview", "Support Process", 90, """# SLA Overview
Priority 1 incidents receive a first response within 1 hour.
Priority 3 requests receive a first response within 72 hours.
SLA clocks pause while we wait for the customer."""),
    ("Data Export Request", "Account", 120, """# Data Export Request
Customers can export their data from Account > Privacy > Export.
The export is a ZIP file delivered by email within 48 hours."""),
    ("Account Deletion and Data Retention", "Account", 500, """# Account Deletion and Data Retention
Deleted accounts are retained for 90 days before permanent removal.
Customers must email support to request deletion.
Billing records are kept for 7 years."""),
    ("Invoice and Tax Information", "Billing", 100, """# Invoice and Tax Information
Invoices include the company name and billing address entered at purchase.
Tax is calculated at checkout based on the billing country."""),
    ("Mobile App Troubleshooting", "Product", 30, """# Mobile App Troubleshooting
If the app crashes on launch, ask the customer to update to the latest version.
Clearing the app cache fixes most login loops."""),
    ("Subscription Cancellation", "Billing", 210, """# Subscription Cancellation
Customers can cancel from Account > Subscription at any time.
Access continues until the end of the billing period.
Annual plans are not prorated."""),
]

# (subject, body, resolution, count)
TICKET_TYPES = [
    ("Password reset link expired", "Customer says the reset link no longer works.",
     "Reset links now expire after 1 hour. Resent a fresh link from the admin console.", 7),
    ("Cannot reset password - no security questions set", "Customer was asked for security questions they never created.",
     "Security questions were retired; verify identity via email plus the last 4 digits of the payment method.", 5),
    ("Lost phone, locked out of two-factor", "Customer lost their authenticator device.",
     "Verified identity and issued a one-time backup code, then helped re-enrol the new device.", 6),
    ("Refund request after 30 days", "Customer bought 20 days ago and wants a refund.",
     "Refunds are accepted within 30 days; processed refund and confirmed timeline.", 8),
    ("Partial refund for annual plan", "Customer wants money back for unused annual months.",
     "Annual plans are now prorated on cancellation; issued prorated refund.", 5),
    ("International shipping delayed", "Parcel to Europe has not arrived after 10 days.",
     "International shipping takes 10-14 business days via the regional warehouse; shared tracking link.", 7),
    ("Tracking number not updating", "Tracking page shows no movement for 3 days.",
     "Tracking updates can lag 48 hours for carrier handover; escalated to the carrier after 72 hours.", 5),
    ("GDPR deletion request status", "Customer asked for all data to be erased.",
     "Deletion requests are completed within 30 days; customers can self-serve from Account > Privacy.", 6),
    ("Need VAT number on invoice", "Business customer needs VAT ID printed on invoice.",
     "Added VAT number under Billing details and regenerated the invoice.", 4),
    ("Cancel annual subscription mid-term", "Customer wants to cancel annual plan early.",
     "Cancelled and applied proration per current policy.", 4),
    ("SSO login with Okta fails", "Enterprise customer cannot sign in through Okta SSO.",
     "Regenerated SAML metadata and asked admin to re-upload the certificate.", 5),
    ("App crashes after update", "Mobile app closes on launch.",
     "Reinstalled the app and cleared cache; fixed in version 4.2.1.", 3),
]

FAILED_SEARCHES = [
    ("password reset link expired", 6, 0), ("reset password security questions", 4, 0),
    ("lost authenticator phone", 5, 0), ("refund after 30 days", 7, 0), ("refund policy days", 4, 0),
    ("prorated refund annual plan", 5, 0), ("international shipping delivery time", 6, 0),
    ("tracking not updating", 4, 0), ("gdpr delete data", 5, 0), ("data deletion how long", 3, 0),
    ("sso okta setup", 6, 0), ("saml certificate renewal", 3, 0), ("vat number invoice", 3, 0),
]
SUCCESS_SEARCHES = [("two-factor authentication", 5), ("data export", 4), ("invoice", 3), ("mobile app crash", 3)]


def seed(conn):
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return False
    rnd = random.Random(42)
    for u, name, role in USERS:
        salt, h = db.hash_pw(DEMO_PASSWORD)
        conn.execute("INSERT INTO users(username,full_name,role,pw_salt,pw_hash) VALUES(?,?,?,?,?)", (u, name, role, salt, h))
    for title, cat, age, body in ARTICLES:
        ts = db.days_ago(age)
        cur = conn.execute("INSERT INTO articles(title,category,body,status,version,last_reviewed,updated_at) VALUES(?,?,?,?,?,?,?)",
                           (title, cat, body, "published", 1, ts, ts))
        conn.execute("INSERT INTO article_versions(article_id,version,title,body,changed_by,note,created_at) VALUES(?,?,?,?,?,?,?)",
                     (cur.lastrowid, 1, title, body, None, "Initial import", ts))
    for subject, body, res, n in TICKET_TYPES:
        for i in range(n):
            conn.execute("INSERT INTO tickets(subject,body,resolution,created_by,created_at) VALUES(?,?,?,?,?)",
                         (subject if i == 0 else f"{subject} (case {i + 1})", body, res, 1, db.days_ago(rnd.randint(1, 80))))
    for q, n, helpful in FAILED_SEARCHES:
        for _ in range(n):
            conn.execute("INSERT INTO search_logs(query,results_count,helpful,user_id,created_at) VALUES(?,?,?,?,?)",
                         (q, 0 if rnd.random() < 0.5 else 1, 0, 1, db.days_ago(rnd.randint(1, 60))))
    for q, n in SUCCESS_SEARCHES:
        for _ in range(n):
            conn.execute("INSERT INTO search_logs(query,results_count,helpful,user_id,created_at) VALUES(?,?,?,?,?)",
                         (q, 1, 1, 1, db.days_ago(rnd.randint(1, 60))))
    db.log(conn, None, "seed", "system", None, "Loaded demo data")
    conn.commit()
    return True
