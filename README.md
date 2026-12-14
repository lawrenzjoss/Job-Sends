# jobpilot

A command-line job application assistant. Every day it:

1. **Finds** open jobs that match your keywords and locations (Remotive, We Work Remotely, Remote OK, your job-alert emails, company career pages).
2. **Scores** each job against your master CV with Claude (0-100), honestly listing matched and missing skills.
3. **Tailors** your CV and writes a cover letter for good matches, using **only facts from your master CV**, and checks this with a validator.
4. **Asks you to approve** each application (Telegram buttons, email, or the terminal).
5. **Emails** the application to the employer, only after you approve it, and only when you turn sending on.
6. **Logs** everything, so `report` shows what was sent, what's pending, what to apply for by hand, and which skills employers keep asking for.

## Safety rules built into the code

| Rule | How it is enforced |
|---|---|
| No fabrication | The tailoring prompt forbids it, and `jobpilot/validator.py` rejects any output whose skills, employers, titles, dates, certifications, projects, numbers or known tool names are not in `data/master_cv.md`. A rejected output gets one retry with the list of problems; if it fails again the job is marked `failed`. |
| Human approval | Only jobs with status `approved` are ever sent. Approval comes from you (Telegram button, `approve`, or `review`). `AUTO_SEND=true` in `.env` is the only way to skip your tap, and it is still limited by the daily cap. |
| DRY_RUN by default | `DRY_RUN=true` (the default, and forced in `--mock`) runs everything but never emails an employer; it writes `email_preview.txt` instead. |
| Respect site rules | Only official APIs, RSS feeds, your own mailbox and career pages whose `robots.txt` allows it (rate-limited, with a clear User-Agent). No LinkedIn automation. Each source file names its data source on its first line. |
| Secrets out of code | Keys and passwords live only in `.env`; `.env`, `data/` and `output/` are git-ignored. |
| Never apply twice | Jobs are de-duplicated by URL and by company + normalized title. A `sends` table with unique keys makes a second email for the same job or company+role impossible, even after a crash. |

---

## Setup

Requires Python 3.11+ (tested on Windows 11 with Python 3.11.9).

```powershell
cd C:\Users\<you>\Job-Sends
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m jobpilot init               # creates data/master_cv.md (template) and the database
copy .env.example .env                # Linux/macOS: cp .env.example .env
```

Then fill in `.env` (below) and `data/master_cv.md` (see "Your master CV").

### Claude access

The easiest way is to sign in with the Anthropic CLI: `ant auth login` (a Claude Console account; no key to copy). jobpilot's Anthropic client picks that sign-in up automatically. Alternatively, create an API key at https://console.anthropic.com and put it in `.env` as `ANTHROPIC_API_KEY=...`.

`CLAUDE_MODEL` defaults to `claude-sonnet-5-5`. `CLAUDE_EFFORT_SCORE` (default `low`) and `CLAUDE_EFFORT_TAILOR` (default `medium`) trade cost against thoroughness. `CLAUDE_REFUSAL_FALLBACK=true` turns on Anthropic's server-side fallback: if the model declines a request for policy reasons, the API retries it on a fallback model within the same call.

### Gmail App Password (for sending)

1. Turn on 2-Step Verification for your Google account: https://myaccount.google.com/security
2. Create an App Password: https://myaccount.google.com/apppasswords (name it "jobpilot").
3. In `.env`: `SMTP_USER=you@gmail.com`, `SMTP_PASSWORD=<the 16-character app password, without spaces>`.
4. `NOTIFY_EMAIL` is where approval emails go if Telegram is not set up (defaults to `SMTP_USER`).

Applications are sent **from** `SMTP_USER`. If the email in your master CV is different, it is set as Reply-To.

### Telegram approval bot (recommended)

1. In Telegram, message **@BotFather**, send `/newbot`, pick a name, and copy the token into `.env` as `TELEGRAM_BOT_TOKEN`.
2. Open your new bot and send it any message (e.g. `/start`).
3. Run `python -m jobpilot bot --minutes 1`. It prints `Message from chat id 123456789`. Put that number in `.env` as `TELEGRAM_CHAT_ID`.
4. From then on, each tailored job arrives as a message with the fit score, the reasoning, missing skills, the job link and the PDFs, plus **Approve / Skip / Edit later** buttons.

Button taps are read when you run `python -m jobpilot bot` (or `bot --minutes -1` to keep listening until Ctrl+C), and automatically at the start of every `run-all`. Taps from any chat other than `TELEGRAM_CHAT_ID` are ignored. Send `/pending` to the bot while `bot` is running to list jobs waiting for you.

If Telegram is not configured (or fails), jobpilot emails you a summary with the files attached, and you approve in the terminal. If email is not configured either, the summary is printed to the console.

### Job-alert emails (recommended: jobs from your own job-site accounts)

jobpilot never logs into job sites. You log in yourself, save searches, and the sites email you new jobs. jobpilot reads those emails. Each site sees only you, so there's no bot activity on your accounts.

1. **Save searches with email alerts**, logged in as you. Use one search per role group, e.g. "virtual assistant", "data entry", "social media", "customer support", "web developer", with location Davao / Philippines / Remote.
   - **JobStreet**: search, then *Save search* and turn email alerts on (daily).
   - **Indeed PH**: search, then *Get new jobs for this search by email*.
   - **Kalibrr**, **OnlineJobs.ph**: turn on their job-alert / saved-search emails in your account settings.
   - **LinkedIn**: alerts are fine for you to read, but jobpilot skips linkedin.com links by design (your "no LinkedIn automation" rule). Apply to those in LinkedIn directly.
2. **In Gmail**, create a filter: *From* contains `jobstreet OR indeed OR kalibrr OR onlinejobs`, then *Apply the label* `JobAlerts` (and *Skip the Inbox* if you like).
3. In Gmail settings, make sure IMAP is on. In `.env`, set `IMAP_USER` (your Gmail) and `IMAP_PASSWORD` (a Gmail App Password; the same one as for sending works).
4. Set `sources.email_alerts: true` in `config.yaml`.

The mailbox is opened read-only, and only the last `email_alerts.days_back` days are read. Alert formats differ by site and change over time. If a site's jobs don't show up after a search, run `python -m jobpilot fetch --source email_alerts -v` and check the log.

**Applying on a site:** most of these jobs are applied to on the site itself. On the review page, *Approve* -> *Open application page* opens the job in your normal browser, where you're logged in. Upload the tailored CV PDF (download link at the top of the CV panel). If the form has a cover-letter box, use *Copy cover letter* to paste it. Then press *I applied*.

---

## Your master CV

`data/master_cv.md` is the single source of truth: jobpilot may **reword, reorder, emphasize or omit** what's there, never add to it. A skill or number that isn't in the file can't appear in any CV or letter.

- Keep the section names (`# Contact`, `# Summary`, `# Education`, `# Experience`, `# Projects`, `# Skills`, `# Certifications`, `# Achievements`).
- Entries use `## Field | Field | Field`, e.g. `## Web Developer | Acme Corp | Jun 2021 - Present | Davao City`.
- Skills: one line per category, `- Programming: HTML, CSS, JavaScript`.
- Replace every `<placeholder>`. Scoring and tailoring refuse to run while placeholders remain.
- Be complete: list every tool you've really used and every result you can stand behind, with numbers written the way you want them quoted.

A filled-in example is in `tests/fixtures/sample_master_cv.md` (a fictional person).

---

## Review website

```powershell
.\.venv\Scripts\python.exe -m jobpilot web          # real jobs (DRY_RUN from .env applies)
.\.venv\Scripts\python.exe -m jobpilot web --mock   # sample data, fake Claude, free: try the flow
```

This opens http://127.0.0.1:8765 in your browser. The site runs only on your computer and is not reachable from other devices.

1. **Search**: press *Start search*. The agent fetches jobs, scores them one at a time, and writes a tailored CV and cover letter for each good fit. The activity log and counters update live. *Stop* finishes the current job and stops.
2. **Review**: as soon as the first CV is ready, *Review* shows the best fit. The job listing (fit score, matched and missing skills, red flags, full description) is on the left. Your tailored CV, cover letter and the exact PDF are on the right.
   - **Approve & apply**: if the posting has an email address, your CV and cover letter PDFs are emailed to it right away. DRY_RUN, the daily cap and never-apply-twice still apply, and in DRY_RUN only a preview is saved. If the posting has no email, the page keeps your files ready with an *Open application page* button. Apply there, then press *I applied*.
   - **Skip** marks the job rejected. **Decide later** moves it to the back of the queue.
   - Then the next job is shown, until the queue is empty. If the agent is still searching, the page waits and opens the next CV by itself.
3. **History**: everything by status. It shows the apply-yourself list (with *I applied*), approved, sent, skipped and low-fit jobs.

Every form on the site carries a secret token, and the site only answers requests addressed to 127.0.0.1/localhost, so other web pages can't press its buttons. Jobs tailored by the scheduled `run-all` also show up in *Review* if they have an email address. Jobs without one go straight to *History > Apply yourself*.

## Commands

Every command accepts `--mock` (offline: fixture jobs, sample CV, mocked Claude, separate database, never sends), `--dry-run` (force DRY_RUN for this run), `--config PATH` and `-v` (debug logs).

| Command | What it does |
|---|---|
| `python -m jobpilot init` | Create `data/master_cv.md` from the template and the database. |
| `python -m jobpilot fetch [--source remotive]` | Fetch from enabled sources, prefilter, save new jobs (duplicates skipped). |
| `python -m jobpilot score [--limit 10]` | Score `found` jobs; below `min_fit_score` -> `low_fit`. |
| `python -m jobpilot tailor [--job-id 12] [--limit 5]` | Tailored CV + cover letter (.docx and .pdf) for `scored` jobs, in `output/<company>_<title>_<date>/`. |
| `python -m jobpilot notify [--resend]` | Send approval requests for tailored jobs (jobs without an email become `manual`). |
| `python -m jobpilot approve 12` / `--reject` / `--later` | Decide on one job. |
| `python -m jobpilot review` | Go through pending jobs in the terminal: approve, reject, later, or open the folder. |
| `python -m jobpilot bot [--minutes 5]` | Process Telegram button taps (`0` = what's waiting, `-1` = until Ctrl+C). |
| `python -m jobpilot send [--job-id 12]` | Email approved applications (respects DRY_RUN and the daily cap). |
| `python -m jobpilot send --job-id 12 --test-to you@gmail.com` | Send that application to yourself only, marked `[TEST]`. Nothing is recorded. |
| `python -m jobpilot run-all [--send]` | Telegram taps -> (with `--send`: email jobs you already approved) -> fetch -> score -> tailor -> approval requests. |
| `python -m jobpilot web [--port 8765] [--no-browser]` | Open the review website (see above). |
| `python -m jobpilot report [--csv jobs.csv]` | Counts by status, sent this week, pending, manual-apply list, top missing skills, Claude cost. |
| `python -m jobpilot export jobs.csv` | All jobs to CSV (opens cleanly in Excel). |
| `python -m jobpilot list [--status manual pending_approval] [--limit 20]` | List jobs. |
| `python -m jobpilot show 12` | Full details of one job. |
| `python -m jobpilot status 12 interview --note "Mon 10am"` | Record an outcome: `replied`, `interview`, `offer`, `employer_rejected`, or `sent` (applied elsewhere), `manual`, `rejected`. |

### Job statuses

`found` -> `scored` | `low_fit` | `filtered_out` -> `tailored` -> `pending_approval` | `manual` -> `approved` | `rejected` -> `sent` -> `replied` / `interview` / `offer` / `employer_rejected`. Anything can end in `failed` (reason in `notes`; see `show <id>`).

---

## First-run checklist

1. **Fill in** `data/master_cv.md` completely and truthfully.
2. **Set up** `.env`: Claude access, Gmail App Password, Telegram (optional). Leave `DRY_RUN=true`.
3. **Try it offline:** `python -m jobpilot run-all --mock`, then `python -m jobpilot report --mock`. Look at `output/_mock/`.
4. **Real jobs, still dry:** `python -m jobpilot run-all`. Check the Claude cost in the log and in `report`.
5. **Review the files** in `output/`: read every CV and cover letter. If something is off, fix the master CV, not the output.
6. **Approve a few jobs**, run `python -m jobpilot send`, and read the `email_preview.txt` files it writes in DRY_RUN.
7. **Turn on sending** (next section) only when you're happy with steps 5 and 6.

## Turning on real sending safely

1. Keep `daily_cap` low at first (`applications.daily_cap: 2` in `config.yaml`).
2. Send yourself a test: `python -m jobpilot send --job-id 12 --test-to you@gmail.com` emails that job's exact application to you with a `[TEST]` subject. It works even with DRY_RUN on, because it never goes to the employer, and it records nothing. Check the subject, body and PDFs.
3. Set `DRY_RUN=false` in `.env`. Leave `AUTO_SEND=false`: you approve every job.
4. Run `python -m jobpilot send`. Each sent job records `applied_at` and the email's Message-ID, and moves to `sent`.

Applications go out as plain text with **PDF attachments only**. If PDF conversion isn't available, sending is blocked for that job; apply by hand with the .docx files.

---

## Scheduling (daily)

### Windows Task Scheduler

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 08:00
```

This registers `jobpilot-daily`, which runs `scripts\run_daily.ps1` (that is, `run-all --send`) every day and appends to `logs\scheduled.log`. It runs while you're logged in, because PDF conversion uses Microsoft Word. Remove it with `Unregister-ScheduledTask -TaskName jobpilot-daily -Confirm:$false`.

To act on Telegram taps faster than once a day, add a second task (e.g. hourly) running:
`.venv\Scripts\python.exe -m jobpilot bot` followed by `.venv\Scripts\python.exe -m jobpilot send`.

### cron (Linux/macOS)

```
0 8 * * * /path/to/Job-Sends/scripts/run_daily.sh
```

On Linux, install LibreOffice for PDF conversion (`sudo apt install libreoffice-writer`).

### GitHub Actions?

Possible but not recommended. The run needs your master CV and the job database between runs, and both are personal data. If you do it, use a **private** repository and store keys as encrypted Actions secrets. Never commit `.env`, `data/` or `output/`. A scheduled task on your own PC is simpler and keeps everything local.

---

## Costs

Each scored job is 1 Claude call; each tailored job is 2 more (CV + cover letter), plus a retry when validation fails. The master CV sits in the cached system prompt, so repeated calls are cheaper. The log line `Token usage this run: ... est. $...` and the `report` command show tokens and estimated cost (prices in `jobpilot/llm.py`). Limit spend with `search.max_jobs_per_run`, a higher `min_fit_score`, or tighter keywords.

---

## Design notes (choices made where the spec left room)

- **Prefilter rules:** a keyword must appear in the job title, or at least twice in the description (one passing mention is not enough). Excluded words are matched in the title (`senior` also matches `Sr.`). Excluded phrases containing a digit (`10+ years`) are also matched in the description. Remote jobs are kept only if they're open to the Philippines/Asia/worldwide: "Remote - USA only" is dropped.
- **Contact email:** taken from the posting only when words like *apply*, *send*, *CV* or *resume* appear right next to it, so footer addresses (security@, support@, privacy@) are not used. You always see the address before approving.
- **Most remote-board jobs have no email:** they say "apply on our site". Those become `manual`, with ready files and the link in `report`. Email-apply jobs come mostly from job-alert emails and local career pages.
- **Approval channel order:** Telegram -> email to you -> console. `run-all` sends nothing unless you pass `--send`, and even then only jobs you approved.
- **AUTO_SEND=true** approves new pending jobs on your behalf. DRY_RUN and the daily cap still apply. Not recommended.
- **Validator limits:** it checks skills, employers, titles, dates, certifications, projects, numbers (including spelled-out numbers like "five"), a vocabulary of ~250 tools/certifications (`jobpilot/vocab.py`), organization names after "at"/"joined", and that each bullet is mostly made of words from your CV. It can't judge every subtle exaggeration, so read the output before approving. If it's too strict for a legitimate rewording, the job fails with the reason in `notes` and you can re-run `tailor --job-id <id>`.
- **Education** and contact details are copied verbatim from the master CV; the model doesn't rewrite them.
- **Daily cap** counts emails sent since midnight in `TIMEZONE` (default Asia/Manila).
- **Prefilter, tool names:** `search.title_only_keywords` (Salesforce, Excel, Canva, WordPress, CRM...) only count when they're in the job title. Sales jobs mention Salesforce constantly, and that isn't a Salesforce job.
- **PDFs on Windows** are made by a private, hidden copy of Word, so a Word document you have open is never touched.
- **--mock** uses its own database (`data/jobpilot.mock.db`) and output folder (`output/_mock/`), so it never mixes with real data.

## Troubleshooting

| Problem | Fix |
|---|---|
| `... still contains placeholders` | Finish `data/master_cv.md`; every `<...>` must be replaced or deleted. |
| `PDF conversion is not available` | Install Microsoft Word (Windows/macOS) or LibreOffice. Without PDFs, applications can't be emailed; apply manually with the .docx. |
| Word pops up / PDF fails in a scheduled run | Run the task only while logged in (the default in `register_task.ps1`). |
| `Gmail rejected the login` | Use an App Password (not your normal password), with 2-Step Verification on. Remove spaces. |
| Telegram buttons do nothing | Taps are processed when `bot` or `run-all` runs. Check that `TELEGRAM_CHAT_ID` matches the chat (run `bot --minutes 1` and send a message). |
| `authentication_error` from Claude | Run `ant auth login`, or set a valid `ANTHROPIC_API_KEY` in `.env`. |
| `rate limited after retries` | The SDK already retried with backoff; the job stays `found` and is retried next run. Lower `max_jobs_per_run`. |
| A job is `failed` | `python -m jobpilot show <id>` shows why (e.g. the validator's findings). Retry with `tailor --job-id <id>`. |
| No jobs kept after fetch | Loosen `search.keywords` / `exclude_keywords`, or check `list --status filtered_out` and `show <id>` for the reason. |
| A source fails | It's logged and skipped; other sources still run. Turn it off in `config.yaml -> sources`. |
| Start over | Delete `data/jobpilot.db` (all history, including the record of what was sent, is lost). |

Logs: `logs/jobpilot.log` (rotating, detailed) and `logs/scheduled.log` (scheduled runs).

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

98 offline tests cover de-duplication, the prefilter, pydantic validation and retry, the no-fabrication validator (including outputs that must fail), approval, Telegram callbacks, the daily cap, DRY_RUN blocking sends, never-twice, a full `--mock` pipeline run, and the review website (approve/skip flow, token and host checks, file access).
