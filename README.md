# DeployEase — Smart AWS Application Deployment & Management Platform

DeployEase is a full-stack AWS EC2 deployment and lifecycle management platform built strictly against the DeployEase Software Requirements Specification (SRS v1.0).

It enables developers and administrators to register applications, connect GitHub repositories, manage predefined deployment templates, run mandatory pre-deployment validation, provision EC2 instances and restricted Security Groups via Boto3 (or explicitly labeled Mock AWS Mode), monitor application health, compare deployments, perform one-click rollback, manage encrypted environment variables, schedule EC2 start/stop windows, estimate cloud costs, track audit activity, and safely destroy environments.

---

## Technology Stack

| Layer | Technologies |
| --- | --- |
| Frontend | HTML5, CSS3, Bootstrap 5, Bootstrap Icons, JavaScript, Chart.js |
| Backend | Python, Flask, Flask REST APIs, Flask-SQLAlchemy, Flask-Login, Flask-WTF (CSRF) |
| Database | MySQL (PyMySQL) — 12 core SRS tables + `platform_settings` |
| Cloud | AWS EC2, IAM, Security Groups, Boto3 (+ explicit Mock AWS Adapter) |
| Templates | PHP (Apache), Laravel (Apache + Composer), Python Flask (Gunicorn + Nginx), Node.js (PM2 + Nginx), WordPress (Apache + PHP) |
| Testing | Pytest & Python `unittest` |

---

## Project Structure

```text
DeployEase/
├── app/
│   ├── __init__.py          # Flask app factory, security headers, blueprint registration
│   ├── extensions.py        # SQLAlchemy, LoginManager, CSRFProtect
│   ├── models/              # 12 SRS database models + PlatformSetting
│   ├── routes/
│   │   ├── auth.py          # Landing, login, register, password reset, profile
│   │   ├── main.py          # Dashboard & module web pages
│   │   └── api.py           # Complete REST APIs for all 19 modules
│   ├── aws/
│   │   └── provider.py      # RealBoto3AWSAdapter & MockAWSAdapter
│   ├── deployment/
│   │   └── engine.py        # Background deployment & one-click rollback engine
│   ├── services/            # Audit, GitHub API, Validation, Health Monitor, Scheduler, Seed
│   ├── templates/           # Jinja2 + Bootstrap 5 views
│   ├── static/              # CSS, JS, logo.svg
│   └── utils/               # Security/Fernet encryption, RBAC decorators, AWS pricing
├── scripts/
│   ├── schema_mysql.sql     # Complete MySQL DDL schema
│   ├── init_db.py           # DB creation, table init & template seeder
│   └── templates/           # 5 bash/User Data deployment template scripts
├── tests/                   # Pytest + unittest suites
├── config.py
├── requirements.txt
├── .env.example
└── run.py
```

---

## Windows Setup Instructions (PowerShell)

```powershell
# 1. Navigate to the project directory
cd C:\Users\sanju\.gemini\antigravity\scratch\DeployEase

# 2. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy environment template and edit credentials
Copy-Item .env.example .env

# 5. Generate a strong SECRET_KEY and FERNET_KEY
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 6. Initialize database (MySQL running locally)
# Option A: Using MySQL (recommended per SRS)
mysql -u root -p < scripts/schema_mysql.sql
python scripts/init_db.py

# Option B: Quick local demo without MySQL server installed
# Set USE_SQLITE=true in .env, then run:
python scripts/init_db.py

# 7. Launch DeployEase
python run.py
```

Open `http://127.0.0.1:5000` in your browser.
> **Note:** The first user account you register automatically receives the **Administrator** role. All subsequent registrations default to **Developer**.

---

## Linux Setup Instructions

```bash
cd DeployEase
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with MySQL credentials, SECRET_KEY, and FERNET_KEY
mysql -u root -p < scripts/schema_mysql.sql
python scripts/init_db.py
python run.py
```

For production on Linux, serve with Gunicorn behind Nginx:
```bash
gunicorn -w 3 -b 127.0.0.1:5000 "app:create_app('production')"
```

---

## AWS IAM Configuration (Least Privilege)

DeployEase runs in **`AWS_MOCK_MODE=true`** by default so no real AWS resources are provisioned or billed during development or demos.

To switch to **Live AWS**, set `AWS_MOCK_MODE=false` in `.env`, supply credentials via environment variables (or attach an EC2 IAM Instance Profile), and attach the least-privilege IAM policy below:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "sts:GetCallerIdentity",
        "ec2:DescribeVpcs",
        "ec2:DescribeImages",
        "ec2:DescribeInstances",
        "ec2:DescribeSecurityGroups",
        "ec2:RunInstances",
        "ec2:StartInstances",
        "ec2:StopInstances",
        "ec2:RebootInstances",
        "ec2:TerminateInstances",
        "ec2:CreateSecurityGroup",
        "ec2:DeleteSecurityGroup",
        "ec2:AuthorizeSecurityGroupIngress",
        "ec2:CreateTags"
      ],
      "Resource": "*"
    }
  ]
}
```

### Security Guardrails Enforced
- AWS keys and GitHub tokens are **never** hardcoded, exposed to frontend JS, or written to deployment logs.
- SSH port 22 **never** allows `0.0.0.0/0` or `::/0`. Specify an authorized IP/subnet in `ALLOWED_SSH_CIDR`.
- Sensitive environment variables are Fernet-encrypted at rest and masked in UI/API responses.
- CSRF protection, `scrypt` password hashing, `HttpOnly`/`SameSite=Lax` cookies, security response headers, and RBAC are enabled.
- EC2 instances launched via Boto3 enforce **IMDSv2** and **encrypted gp3 EBS volumes**.

---

## Running Tests

```powershell
pytest -v
python -m unittest tests/test_security_unittest.py -v
```

---

## Troubleshooting

- **MySQL connection refused**: Verify the MySQL service is running and `DATABASE_URL` / `DB_*` values match your user and password. For quick offline testing, set `USE_SQLITE=true` in `.env`.
- **`PyMySQL` missing**: Ensure your virtual environment is activated and run `pip install -r requirements.txt`.
- **GitHub API rate limit / offline warning**: Public repos can hit unauthenticated rate limits. Add a personal access token (never committed) to `GITHUB_DEFAULT_TOKEN` or per-application settings.
- **Validation failed on SSH CIDR**: Replace `0.0.0.0/0` with your own IP, e.g. `203.0.113.10/32`.
- **Cost disclaimer**: DeployEase estimates EC2 cost via `Hourly Instance Rate × Running Hours`. Estimates are not actual AWS billing amounts and exclude storage, data transfer, snapshots, and taxes.
