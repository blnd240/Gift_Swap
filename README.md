# 🎁 Mystery Gift Swap

Members write a wishlist, the organizer runs a secret draw, and each member sees only the person they buy a gift for.
Nobody, not even the organizer, can see the full list of pairs. All data is invented and the app runs on 127.0.0.1 only.

## How to run

For an existing database, back it up and run `python -m flask --app app upgrade-db`
with your existing environment before starting the updated app. This adds the
settings table without resetting the draw. Skip seeding for existing databases.

You need Python 3.10 or newer. Open a terminal in the project folder.

**1. Create and activate a virtual environment**

| macOS | Windows |
|---|---|
| `python3 -m venv venv` | `python -m venv venv` |
| `source venv/bin/activate` | `venv\Scripts\activate` |

On Windows PowerShell, if activation is blocked, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or use Command Prompt instead.

**2. Install the packages**

```
pip install -r requirements.txt
```

**3. Create your `.env` file**

| macOS | Windows |
|---|---|
| `cp .env.example .env` | `copy .env.example .env` |

Then generate the two secret keys:

```
python -c "import secrets; print(secrets.token_hex(32))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Open `.env` and paste the first one as `SECRET_KEY` and the second as `FERNET_KEY`.
Never share your `.env` file or commit it to Git.

**4. Create the database and start the app**

```
python seed.py
python app.py
```

Open http://127.0.0.1:5000 in your browser. Stop the app with Ctrl+C.
`python seed.py` always starts again from a fresh database with the test accounts below.

## Test accounts (created by `seed.py`)

| Username | Password | Role |
|---|---|---|
| organizer | Organizer#2026 | organizer |
| alan | Member#2026 | member |
| sara | Member#2026 | member |
| dilan | Member#2026 | member |
| rebin | Member#2026 | member |
| hana | Member#2026 | member |

## Settings in `.env`

| Setting | What it does |
|---|---|
| `SECRET_KEY` | Signs the login cookie so nobody can change it. |
| `FERNET_KEY` | Encrypts who each person buys for in the database. |
| `HOST`, `PORT` | Where the app listens (default `127.0.0.1` and `5000`). |
| `RBAC_ON` | Only the organizer may open the Admin page and run the draw. `1` = on, `0` = off. |
| `CSRF_ON` | Every form needs a secret token, so fake forms from other websites are blocked. `1` = on, `0` = off. |
| `LIMIT_ON` | At most 5 login attempts per minute from the same IP address. `1` = on, `0` = off. |
| `LOG_FILE` | Optional. Where the log is written. Leave it out to use `app.log` next to `app.py`. |

Keep all three switches on (`1`). Use `0` only to show the attack during a demo.
When the app starts it prints whether RBAC, CSRF and the rate limit are ON or OFF.
Restart the app after changing `.env`.

## GitHub, CI, Docker and Kubernetes

The repository includes a GitHub Actions workflow at `.github/workflows/ci.yml`. In GitHub, add an Actions repository secret named `SECRET_KEY` under **Settings → Secrets and variables → Actions**. The workflow exposes it only as an environment variable while running pytest; tests use their own temporary test keys. Never put a real key in a commit.

To demonstrate the collaboration and branch protections, create a public GitHub repository, add your partner under **Settings → Collaborators**, and push this project. Each person should configure their own Git identity locally (`git config user.name` and `git config user.email`), make small commits on a branch, push it, then open a pull request for partner review. In **Settings → Rules → Rulesets**, create an active branch ruleset for `main`, require pull requests with one approval, and require the `pytest` status check. Confirm both contributors appear in the commit history. Collaborators, the repository secret, the ruleset and the reviews are set up on the GitHub website.

For a local Docker run, copy `.env.example` to `.env` and replace the two key placeholders with generated values (without quotes). Build and run:

```
docker build -t myapp:v1 .
docker run --rm -p 5000:5000 --env-file .env myapp:v1
```

Then open http://127.0.0.1:5000. Inside the container the app always listens on `0.0.0.0` (the `HOST` in `.env` is ignored there), and it runs as a normal user, not root.
`.dockerignore` keeps `.env`, `.git`, virtual environments, local databases, tests, and evidence out of the image. Check with `docker run --rm myapp:v1 ls -a`: there is no `.env` in the list.

To apply the Kubernetes resources to a cluster where `myapp:v1` is available, first create the Secret from your local `.env`, then apply the manifests and forward the service port:

```
kubectl create secret generic giftswap-secrets --from-env-file=.env
kubectl apply -f deployment.yaml
kubectl apply -f service.yaml
kubectl rollout status deployment/giftswap
kubectl port-forward service/giftswap 5000:5000
```

Open http://127.0.0.1:5000. To demonstrate replacement, run `kubectl get pods -w` in another terminal, delete one `giftswap` pod, and watch the Deployment create a replacement. The requested two-replica configuration uses the app's default local SQLite database, which is separate and ephemeral in each pod; it is suitable for demonstrating Kubernetes recovery, not for a shared production gift swap. A production deployment needs shared durable database storage and appropriate secret management.

## How to demo the three switches

For each demo: set the switch to `0` in `.env`, restart the app, show the attack working,
then set it back to `1`, restart, and show the attack being blocked.
Every blocked attempt is also written to `app.log`.

**RBAC_ON (who may open the Admin page)**
1. Log in as `sara` (a member) and type http://127.0.0.1:5000/admin in the address bar.
2. `RBAC_ON=0`: sara sees the Admin page and could run the draw.
   `RBAC_ON=1`: sara gets a 403 page ("You are not allowed to do that.").
3. Log in as `organizer`: the Admin page always works.

**CSRF_ON (fake forms from another website)**

`attacker_site/index.html` is **not part of the app**. It is a fake "You won a free gift card!"
page that secretly sends a form to `/wishlist` to replace your wishlist with "Socks. Only socks."

1. Start the app: `python app.py`
2. In a second terminal (venv activated, same project folder), start the fake site on port 8000:
   `python -m http.server 8000 --bind 127.0.0.1 --directory attacker_site`
3. Log in to the app as `sara`, then open http://127.0.0.1:8000 in the same browser.
4. `CSRF_ON=0`: sara's wishlist changes to "Socks. Only socks."
   `CSRF_ON=1`: a 400 page ("This form didn't come from our site, so we blocked it.") and nothing changes.

Stop both with Ctrl+C. Put sara's wishlist back afterwards (or run `python seed.py`).

**LIMIT_ON (password guessing)**
1. Go to the login page and type `sara` with a wrong password 6 times in a row.
2. `LIMIT_ON=0`: all 6 tries just say "Invalid username or password."
   `LIMIT_ON=1`: the 6th try gets a 429 page ("Too many login attempts. Wait a minute and try again."),
   even with the correct password.
3. Wait one minute (or restart the app) to be able to log in again.

## How to run the tests

With the venv activated, in the project folder:

```
pytest -v
```

The tests use their own temporary database and log file and their own test keys,
so they do not need the app to be running and never touch `giftswap.db` or `app.log`.
They check login, hashing, validation, the draw, encryption, all three switches (on and off),
and that errors show our own error page.

## Evidence

The `evidence/` folder has screenshots, log extracts and test output for each switch,
showing the attack working with the switch off and blocked with it on.

## Note for Mac users

If you see an empty 403 page on port 5000, turn off AirPlay Receiver
(System Settings > General > AirDrop & Handoff).
