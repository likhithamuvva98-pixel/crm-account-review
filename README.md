# Bellhaven CRM sync

Compares the Bellhaven Senior Living website with the CRM, suggests fixes with evidence, and writes a fix to the CRM only after a person approves it.

## How to run it

1. Install the libraries: `python3 -m pip install -r requirements.txt`
2. Save your CRM API token in a file called `token.txt` in this folder.
3. Collect and match: `python3 run_daily.py`
4. Review: `python3 review.py`, then open http://127.0.0.1:5050

## The files

| File | What it does |
|---|---|
| `scraper.py` | Reads every community from the website into `communities.csv` |
| `get_accounts.py` | Downloads every CRM account into `accounts.csv` |
| `match.py` | Compares the two and saves suggested fixes in `fixes.json` |
| `review.py` | The review page. The only script that writes to the CRM |
| `run_daily.py` | Runs the first three scripts in order |
| `schedule.cron` | The daily schedule |

## How matching works

A CRM account matches a community when the city and state are the same, and either the street or the exact name is the same. Streets are cleaned first, so "Road" and "Rd" count as the same.

| Type | When | What Approve does |
|---|---|---|
| Update | The parent, name, street, zip or care type is wrong | Changes the ticked fields |
| New account | No CRM account matches | Creates it under Bellhaven |
| Duplicate | Several accounts match one community | Marks the extra copy Inactive and sets `duplicate_of_account` |
| Change of ownership | Wrong parent, with revenue and an unpaid balance | Creates a new account and sets `chow_current_account` on the old one, which keeps its parent |
| Sold | Not on the website, another company has an account at the address, and it has revenue and an unpaid balance | Sets `chow_current_account` to that account |
| Needs review | Not on the website, and none of the above | Sets the status to Needs Review |
| Phone only | Only the phone differs | Optional: changes the phone |

When several accounts match, the one to keep gets the most points: 4 if it is already under Bellhaven, 2 if its phone matches the website, 1 if it is under Harborview, which the website says joined Bellhaven in 2025.

## Safe to run every day

- Each decision is saved in `decisions.json`, so a decided fix isn't suggested again.
- Accounts already marked as duplicates or linked to a new owner are skipped.
- The scraper stops if it finds fewer communities than the directory lists.
- Before writing, the review page checks that the account hasn't changed since it was downloaded.
- If creating an account works but linking it fails, trying again reuses the account it created.
