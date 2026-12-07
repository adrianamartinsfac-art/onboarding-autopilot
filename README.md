# Onboarding Autopilot

**New hires get answers. Trainers get their week back.**

The AI buddy that knows when to say *"ask your trainer"*, and the Slack form that does all the onboarding admin in one go.

Built by a customer care trainer for the two problems every onboarding has: the same questions over and over, and the same admin every single class.

🌐 **Live page + demo videos:** [nimbo.kallisteris.com](https://nimbo.kallisteris.com)

> Nimbo and its brands, Aglaia and Kairos, are fictional companies created for this project. No real customer or employee data is used.

---

## What it does

### 1. 🤖 A buddy that knows when to stop
New hires ask questions in Slack. The buddy answers **only** from the company playbook (98 situations, 16 processes, 69 templates), names its source, and links the exact training slide where the topic was taught.

Not in the playbook? It says *"ask your trainer"*. It never guesses.

- **Exam:** 31/31 on a fixed question set. That includes questions it must refuse and prompt-injection attempts ([report](bot/exam/report.md))
- **Personality:** a smart-ass senior colleague, with a one-liner joke, then the facts, 100% accurate

### 2. 📝 One form, zero admin
The trainer fills in `/new-hire` in Slack. The bot then:

| Step | What happens |
|---|---|
| Class channel | Creates `#class-[date]` and posts the class links |
| Class sheet | A Google Sheet with only the tools each hire needs, real-date attendance, a brand-aware 10-day training plan, results with automatic status, and links to every deck |
| Access | Opens one **Jira** ticket per tool (IT and brand), already written. The sheet ticks itself |
| Meetings | A **Zoom** training room and a Meet the Team call, plus **Google Calendar** invites for the hire, supervisor and buddy |
| Welcome email | Drafted from the trainer's template and sent from **Gmail** on the Friday before the start (or right away, with one click) |
| Supervisor | Confirms with one button. No answer in 2 business days? A reminder |
| Every morning | A tip of the day lands in the class channel |

### 3. 📚 Training decks that can't drift
17 Google Slides decks generated from the playbook, every slide citing its source. An automated checker reads **every fact on every slide** against the guidelines: **366/366 match**. Change a rule, and you know which decks to re-check.

---

## How it's built

I designed the product, wrote the playbook, and set the rules and tests. Claude Code wrote the code under my direction, and nothing shipped until it passed.

| Part | Tech |
|---|---|
| Bot | Python · Slack Bolt in **Socket Mode** (outbound only, no open ports) · runs as a systemd service |
| AI | Claude API (Claude Haiku 5.5) with **prompt caching**: the whole playbook sits in a cached system prompt, so each question is cheap and fast |
| Evals | A fixed exam ([`exam.py`](bot/exam.py)) plus an **LLM-as-judge** fact checker for the decks ([`deck_check.py`](bot/deck_check.py)): every claim is judged twice, the stricter verdict wins, plus a deterministic number check |
| Integrations | Google Sheets · Slides · Drive · Calendar · Gmail · Jira Cloud REST · Zoom Server-to-Server OAuth |
| Site | Static HTML on Cloudflare Workers |
| Built with | Claude Code |

## Design decisions

- **Grounded or silent.** The model only answers from the playbook, and it has one fixed fallback line. A buddy that invents a refund rule is worse than no buddy.
- **Test every claim.** Bot answers get an exam, and deck facts get a checker. A change ships only when the scores are back to 100%.
- **Least privilege.** Google `drive.file` (the bot sees only files it created), `calendar.events`, and `gmail.send` (send only, it can't read the mailbox). Zoom can create meetings, not delete them.
- **Humans stay in the loop.** The welcome email shows a preview first, the supervisor confirms with a button, and only trainers can run `/new-hire`.
- **Safe by default.** User input is sanitised before it reaches Sheets (no formula injection) or Slack (no `@here` injection). Secrets live in locked files and never in git. [`healthcheck.py`](bot/healthcheck.py) checks all 12 connections and security basics in one command.

## Repo map

```
bot/
  nimbo_buddy.py      the Slack buddy (entry point)
  new_hire.py         the /new-hire flow
  google_sheets.py    class sheet builder
  decks.py            training deck builder
  deck_check.py       LLM-as-judge fact checker for the decks
  jira_access.py      access request tickets
  zoom_links.py       Zoom rooms
  calendar_invites.py calendar invites
  welcome_email.py    welcome email (preview + scheduled send)
  confirm.py          supervisor confirmation + reminder
  daily_tips.py       tip of the day
  exam.py             the buddy's exam → exam/report.md
  healthcheck.py      one-command health check
content/
  guidelines/         the playbook (CSV)
  trainers-guide/     checklist, training plan, templates, tips
  decks/              deck specs (JSON) + fact-check reports
site/                 nimbo.kallisteris.com
```

## What's next
- **Early warning:** quiz scores plus buddy questions flag a struggling trainee on Day 3, not Day 10.
- **A playbook that learns:** questions the buddy couldn't answer become draft guideline updates for the trainer to approve.
- **Meet the team, scheduled:** free/busy checks to find a slot everyone can make.

---

**Adriana Martins** · Customer care trainer turning onboarding into a product · [nimbo.kallisteris.com](https://nimbo.kallisteris.com)
