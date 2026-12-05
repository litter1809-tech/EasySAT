"""Legal copy, version metadata, and mandatory trademark disclaimer for EasySAT."""

from __future__ import annotations

TOS_VERSION = "1.0"

TRADEMARK_DISCLAIMER = (
    "SAT® and Bluebook™ are trademarks registered by the College Board, "
    "which is not affiliated with, and does not endorse, EasySAT."
)

TERMS_OF_SERVICE_MD = f"""# Terms of Service

**Effective Version:** {TOS_VERSION}

Welcome to EasySAT. By creating an account or using this application, you agree to these Terms of Service.

## 1. Eligibility (13+ Age Requirement)
You must be at least **13 years old** to create an account or use EasySAT. By checking the signup confirmation box, you confirm that you meet this age requirement.

## 2. Educational Purpose & No Score Guarantee
EasySAT is an independent educational Digital SAT practice tool provided **"as-is"** and **"as available"** without warranties of any kind. Estimated scores and mock results are study indicators only and do not guarantee any official SAT score outcome.

## 3. Acceptable Use
You agree to use EasySAT solely for personal, non-commercial test preparation. You must not scrape content, run automated bots against the service, attempt to bypass authentication or row-level security controls, or interfere with service availability for other learners.

## 4. Service Changes and Suspension
EasySAT is offered as a free study service. We may update, suspend, or discontinue features or suspend accounts involved in abuse or violations of these Terms.

## 5. Trademark & Affiliation Disclaimer
{TRADEMARK_DISCLAIMER}
"""

PRIVACY_POLICY_MD = """# Privacy Policy

EasySAT is built to help students study for the Digital SAT while collecting the minimum data needed to persist progress across sessions.

## 1. Information We Collect
- **Account Credentials:** Your email address and password. Passwords are transmitted over HTTPS/TLS directly to Supabase Auth, hashed with bcrypt, and **never** stored in plaintext by EasySAT.
- **Study Activity:** Your target SAT score, diagnostic and drill responses, adaptive sub-skill ratings, spaced-review schedule, timed mock attempts, estimated score snapshots, self-logged official Bluebook scores, and question flags.
- **What We Do Not Collect:** We do not collect your real name, phone number, school, mailing address, or birthdate.

## 2. How We Protect Your Data
All user records are isolated per account in managed Postgres using Row-Level Security (`auth.uid() = user_id`) so only your authenticated session can read or update your study history.

## 3. Zero Sale or Advertising Sharing
Your email address and study data are **never sold** and are never shared with advertisers or third-party data brokers.

## 4. Data Export and Permanent Deletion
You remain in control of your data at all times:
- **Export:** Open **Account Settings** and click **Download My Data** to download a JSON copy (`easysat-export.json`) of your profile and study records.
- **Permanent Deletion:** Open **Account Settings**, type `DELETE`, and click **Delete My Account** to permanently erase your authentication credentials and cascade-delete all study records.
"""
