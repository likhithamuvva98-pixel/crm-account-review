# The review page: shows each suggested fix, and only writes to the CRM when you click Approve
import hashlib
import json
import os
from datetime import datetime

import requests
from flask import Flask, redirect, render_template_string, request, url_for

api = "https://analyst-assessment-production.up.railway.app/api/v1"
DECISIONS_FILE = "decisions.json"

# Flask turns this script into a small website that runs only on your computer
app = Flask(__name__)


# ---------- REMEMBERING DECISIONS ----------

# Read past decisions. The file does not exist until the first decision
def load_decisions():
    if os.path.exists(DECISIONS_FILE):
        return json.load(open(DECISIONS_FILE))
    return {}


# Give each fix a fingerprint made from its details. The same fix always gets the
# same fingerprint, which is how a second run knows it was already decided
def fingerprint(fix):
    changes = {field: value for field, value in fix["changes"].items() if field != "note"}
    account_id = fix["account"]["account_id"] if fix["account"] else fix["name"]
    # A phone-only fix is the same kind of change as an update
    fix_type = "update" if fix["type"] == "phone only" else fix["type"]
    text = json.dumps([fix_type, account_id, changes], sort_keys=True)
    return hashlib.md5(text.encode()).hexdigest()


# "leftover" is the part of a suggestion you did not take. We remember it too,
# so tomorrow's run does not ask about it again
def save_decision(fix, decision, changes={}, leftover=None):
    decisions = load_decisions()
    decisions[fingerprint(fix)] = {
        "decision": decision, "type": fix["type"], "name": fix["name"],
        "when": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "fields": [LABELS[field] for field in changes],
        "leftover": fingerprint(leftover) if leftover else None,
    }
    with open(DECISIONS_FILE, "w") as file:
        json.dump(decisions, file, indent=2)


# ---------- TALKING TO THE CRM ----------

# Send one request to the CRM. GET reads, POST creates, PATCH changes
def crm(method, path, **details):
    token = open("token.txt").read().strip()
    response = requests.request(method, api + path, timeout=30,
                                headers={"Authorization": "Bearer " + token}, **details)
    if not response.ok:
        raise Exception("The CRM said no: " + str(response.status_code) + " " + response.text[:200])
    return response.json()


# Stop if the account changed in the CRM after we made the suggestion
def check_not_changed(old):
    now = crm("GET", "/accounts/" + old["account_id"])
    for field in ["name", "parent_id", "status", "billing_street", "billing_zip", "care_type", "phone",
                  "lifetime_revenue", "outstanding_ar"]:
        value = "" if now[field] is None else str(now[field])
        if value != old[field]:
            raise Exception(field + " changed in the CRM. Run get_accounts.py and match.py again.")


# Change an account, then read it back to be sure the change was saved
def update_account(account_id, changes):
    crm("PATCH", "/accounts/" + account_id, json=changes)
    now = crm("GET", "/accounts/" + account_id)
    for field, value in changes.items():
        if now[field] != value:
            raise Exception("The CRM did not save " + field + ".")


# Look for an account at the same address and parent, and return its ID
def find_account(details):
    search = {"city": details["billing_city"], "state": details["billing_state"], "page_size": 50}
    for account in crm("GET", "/accounts", params=search)["data"]:
        if (account["billing_street"] == details["billing_street"]
                and account["parent_id"] == details["parent_id"]):
            return account["account_id"]
    return None


# Create an account. If an earlier try already created it, only correct its details
def create_account(details):
    existing_id = find_account(details)
    if existing_id:
        update_account(existing_id, details)
        return existing_id
    crm("POST", "/accounts", json=details)
    new_id = find_account(details)
    if new_id is None:
        raise Exception("The CRM did not save the new account.")
    return new_id


# Write the approved changes, and return the ID of the account they went to
def apply_fix(fix, changes):
    if fix["account"]:
        check_not_changed(fix["account"])

    if fix["type"] == "new account":
        return create_account(changes)

    if fix["type"] == "change of ownership":
        # The billing rule: create the new account, then only link the old one to it
        new_id = create_account(changes)
        update_account(fix["account"]["account_id"], {"chow_current_account": new_id})
        return new_id

    update_account(fix["account"]["account_id"], changes)
    return fix["account"]["account_id"]


# ---------- YOUR EDITS ----------

# Fields you can type over. Parent, status and links stay locked because the billing
# rule depends on them. Street and city stay locked because matching uses them
EDITABLE = ["name", "billing_zip", "phone", "note"]


# These two types have a tick box for each field. The other types need all their fields
HAS_TICKS = ["update", "phone only"]


# Work out what to send: the suggestion, minus anything unticked, plus anything you typed.
# The page puts the fix's key in front of each box's name, because one page holds many fixes
def chosen_changes(key, fix, form):
    ticked = form.getlist(key + "-use")
    changes = {}
    for field, value in fix["changes"].items():
        if fix["type"] in HAS_TICKS and field != "note" and field not in ticked:
            continue
        if field in EDITABLE:
            value = form.get(key + "-" + field, value).strip()
        changes[field] = value

    if list(changes) == ["note"]:
        raise Exception("Tick at least one field, or click Reject.")
    if changes.get("name") == "":
        raise Exception("The name cannot be blank.")
    zip_code = changes.get("billing_zip", "00000")
    if not (zip_code.isdigit() and len(zip_code) == 5):
        raise Exception("The zip must be 5 digits.")

    # Unless you typed your own note, write one that lists exactly what is being changed
    if fix["type"] in HAS_TICKS and changes["note"] == fix["changes"]["note"]:
        old = fix["account"]
        parts = []
        for field, value in changes.items():
            if field == "parent_id":
                parts.append("Old parent: " + (old["parent_name"] or "none") + ". New parent: Bellhaven Senior Living.")
            elif field != "note":
                label = LABELS[field].lower()
                parts.append("Old " + label + ": " + (old[field] or "blank") + ". New " + label + ": " + value + ".")
        changes["note"] = " ".join(parts)
        if old["note"]:
            changes["note"] = old["note"] + " | " + changes["note"]
    return changes


# The suggested values that you unticked or typed over.
# These are the six things match.py checks, so it would suggest them again tomorrow
def leftover_changes(fix, changes):
    return {field: value for field, value in fix["changes"].items()
            if field in ["name", "parent_id", "billing_zip", "billing_street", "care_type", "phone"] and changes.get(field) != value}


# ---------- WORDS SHOWN ON THE PAGE ----------

# The types in the filter, in order, and what Approve does for each type
GROUPS = {
    "update": "Update the fields below.",
    "new account": "Create this account under Bellhaven.",
    "duplicate": "Mark as Inactive and point it to the account we keep.",
    "change of ownership": "Create a new account under Bellhaven and link this one to it. This one keeps its parent.",
    "sold": "Link to the new owner's account. Nothing else changes.",
    "needs review": "Mark as Needs Review, so a person checks it.",
    "phone only": "Optional: replace the phone with the website's number.",
}

# Friendly names for the CRM's field names
LABELS = {
    "name": "Name", "parent_id": "Parent", "billing_street": "Street", "billing_city": "City",
    "billing_state": "State", "billing_zip": "Zip", "care_type": "Care type", "phone": "Phone",
    "status": "Status", "note": "Note", "duplicate_of_account": "Duplicate of",
    "chow_current_account": "Linked new account", "lifetime_revenue": "Lifetime revenue",
    "outstanding_ar": "Unpaid balance", "account_id": "Account ID",
}

# Every row of the comparison table: CRM field, then website field.
# None means the website does not have it
COMPARE = {
    "name": "name", "parent_id": None, "billing_street": "street", "billing_city": "city",
    "billing_state": "state", "billing_zip": "zip", "care_type": "care", "phone": "phone",
    "lifetime_revenue": None, "outstanding_ar": None, "account_id": None,
}


# ---------- THE PAGE ----------

# Each fix is one row with its change, its reason and its buttons, so most fixes
# can be decided without opening anything. "Details" opens the full comparison
PAGE = """
<!doctype html>
<title>Bellhaven CRM review</title>
<style>
  * { box-sizing: border-box; }
  body { max-width: 1060px; margin: 0 auto; padding: 28px 24px 110px; font: 15px/1.45 system-ui, sans-serif; color: #1d2733; background: white; }
  h1 { font-size: 24px; margin: 0; }
  p { margin: 3px 0 0; }
  a, summary { color: #0b5cad; }
  .small { color: #566371; }
  .top { display: flex; gap: 8px; margin: 18px 0 10px; }
  .tab { display: block; padding: 7px 14px; border: 1px solid #8b97a3; border-radius: 5px; color: #1d2733; font-weight: 600; text-decoration: none; }
  .picked { background: #0b5cad; border-color: #0b5cad; color: white; }
  .filter { position: relative; margin: 0; }
  .filter summary { list-style: none; }
  .filter summary::-webkit-details-marker { display: none; }
  .filter summary::after { content: " \\25BE"; }
  .search { width: 270px; margin-left: auto; padding: 7px 12px; font: inherit; border: 1px solid #8b97a3; border-radius: 5px; }
  .search::placeholder { color: #566371; }
  [hidden] { display: none !important; }
  .choices { position: absolute; z-index: 3; top: 44px; left: 0; width: 270px; padding: 10px 16px; border: 1px solid #8b97a3; border-radius: 5px; background: white; box-shadow: 0 6px 18px rgb(0 0 0 / 15%); }
  .choices label { display: block; padding: 5px 0; }
  .bar { position: sticky; top: 0; z-index: 1; display: flex; align-items: center; justify-content: space-between; padding: 10px 0; background: white; border-bottom: 1px solid #c9d1d9; }
  .row { display: grid; grid-template-columns: 30px 1fr auto; padding: 15px 0; border-bottom: 1px solid #d5dbe1; scroll-margin-top: 60px; }
  .name { font-weight: 600; font-size: 16px; }
  .type { color: #566371; margin-left: 8px; }
  .check { color: #8a4b00; font-weight: 600; }
  .buttons { display: flex; gap: 8px; align-items: flex-start; margin-left: 20px; }
  button { font: inherit; font-weight: 600; padding: 7px 16px; border-radius: 5px; border: 1px solid #8b97a3; background: white; cursor: pointer; }
  .approve { background: #0a6b3d; border-color: #0a6b3d; color: white; }
  .old { color: #a02c2c; } .new { color: #0a6b3d; font-weight: 600; }
  details { margin-top: 6px; } summary { cursor: pointer; }
  input[type=checkbox] { width: 17px; height: 17px; vertical-align: -3px; margin: 3px 6px 0 0; }
  input[type=text] { width: 100%; font: inherit; color: #0a6b3d; font-weight: 600; padding: 5px 9px; border: 1px solid #8b97a3; border-radius: 4px; background: white; }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; margin-top: 8px; }
  th, td { text-align: left; vertical-align: top; padding: 6px 12px 6px 0; border-bottom: 1px solid #e3e8ec; overflow-wrap: anywhere; }
  th { color: #566371; font-weight: 500; }
  .message { position: fixed; bottom: 20px; left: 50%; transform: translateX(-50%); z-index: 2; width: min(700px, 92%); padding: 12px 16px; border-radius: 5px; background: #0a4f2e; color: white; }
  .error { background: #8d2222; }
</style>

<h1>Bellhaven CRM review</h1>
<p class="small">{{ to_review }} to review, {{ decisions|length }} decided. Nothing changes in the CRM until you approve it.</p>
{% if done or error %}<p class="message {% if error %}error{% endif %}">{{ done }} {{ error }}</p>{% endif %}

<div class="top">
  <a class="tab {% if not types %}picked{% endif %}" href="/">All ({{ to_review }})</a>
  <!-- Ticking a type reloads the list right away. "menu" keeps the dropdown open meanwhile -->
  <form method="get" action="/" onchange="this.submit()">
    <input type="hidden" name="menu" value="open">
    {% set filtering = types and types != ["decided"] %}
    <details class="filter" {% if menu_open %}open{% endif %}>
      <summary class="tab {% if filtering %}picked{% endif %}">{{ types|join(", ")|capitalize ~ " (" ~ rows|length ~ ")" if filtering else "Filter by type" }}</summary>
      <div class="choices">
        {% for name in groups %}
        <label><input type="checkbox" name="type" value="{{ name }}" {% if name in types %}checked{% endif %}>{{ name|capitalize }} ({{ counts[name] }}){{ ", optional" if name == "phone only" }}</label>
        {% endfor %}
      </div>
    </details>
  </form>
  <a class="tab {% if types == ["decided"] %}picked{% endif %}" href="/?type=decided">Decided ({{ decisions|length }})</a>
  <input type="search" class="search" id="search" value="{{ search }}" placeholder="Search name, city or owner" aria-label="Search this list" autocomplete="off">
</div>
<p id="no-match" style="margin-top: 20px" hidden>No match in this list.{% if not types %} Fixes where only the phone differs are under Filter by type.{% endif %}</p>

<script>
  // Close the dropdown when you click anywhere else
  document.addEventListener("click", event => {
    const menu = document.querySelector(".filter");
    if (!menu.contains(event.target)) menu.open = false;
  });
</script>

{% if types == ["decided"] %}
<table>
  <tr><th>Name</th><th>Type</th><th>Decision</th><th>Fields written</th><th>When</th></tr>
  {% for item in decisions.values()|list|reverse %}
  <tr data-search="{{ [item.name, item.type, item.decision]|join(" ")|lower }}"><td>{{ item.name }}</td><td>{{ item.type|capitalize }}</td><td>{{ item.decision|capitalize }}</td><td>{{ (item.fields or [])|join(", ") }}</td><td>{{ item.when }}</td></tr>
  {% endfor %}
</table>

{% elif not rows %}
<p style="margin-top: 20px">Nothing is waiting here.</p>

{% else %}
<form method="post" action="/decide">
<!-- This hidden button stops the Enter key from approving by accident -->
<button disabled hidden></button>
<!-- Sends the search along, so the list is still narrowed after a decision -->
<input type="hidden" name="search" id="kept-search" value="{{ search }}">
{% for name in types %}<input type="hidden" name="type" value="{{ name }}">{% endfor %}

<div class="bar">
  <label><input type="checkbox" id="all">Select all, except those that need a closer look</label>
  <button class="approve" name="approve_selected" value="yes">Approve selected (<span id="count">0</span>)</button>
</div>

{% for key, fix in rows %}
{% set site = fix.community %}{% set old = fix.account %}{% set ticks = fix.type in has_ticks %}
<div class="row" id="{{ key }}" data-search="{{ ([fix.name, fix.type, fix.reason] + (old or {}).values()|list + fix.changes.values()|list)|join(" ")|lower }}">
  <input type="checkbox" class="pick" name="pick" value="{{ key }}" aria-label="Select {{ fix.name }}" {% if fix.check %}data-check="yes"{% endif %} {% if typed and key in typed.getlist("pick") %}checked{% endif %}>
  <div>
    <span class="name">{{ fix.name }}</span><span class="type">{{ fix.type|capitalize }}</span>

    {% if ticks %}
      {% for field, value in fix.changes.items() if field != "note" and (field != "phone" or fix.type == "phone only") %}
      <p>{{ labels[field] }}: <span class="old">{{ (old.parent_name if field == "parent_id" else old[field]) or "blank" }}</span> → <span class="new">{{ "Bellhaven Senior Living" if field == "parent_id" else value }}</span></p>
      {% endfor %}
    {% else %}
      <p class="new">{{ groups[fix.type] }}</p>
    {% endif %}
    <p class="small">{{ fix.reason }}</p>
    {% if fix.check %}<p class="check">Look closer: {{ fix.check }}</p>{% endif %}

    <details {% if key in open_keys %}open{% endif %}>
      <summary>Details and edit</summary>
      <table>
        <tr><th style="width: 130px">Field</th><th>CRM now</th><th>Website</th><th style="width: 100px">{% if ticks %}Update?{% endif %}</th></tr>
        {% for field, site_field in compare.items() %}
        {% set differs = ticks and field in fix.changes %}
        <tr>
          <td>{{ labels[field] }}</td>
          <td>{% if not old %}No account{% elif field == "parent_id" %}{{ old.parent_name or "blank" }}{% elif field in ["lifetime_revenue", "outstanding_ar"] %}${{ "{:,}".format(old[field]|int) }}{% else %}{{ old[field] or "blank" }}{% endif %}</td>
          <td>{% if differs and field in editable %}<input type="text" name="{{ key }}-{{ field }}" aria-label="{{ labels[field] }}" value="{{ typed[key ~ "-" ~ field] if typed else fix.changes[field] }}">{% elif not site %}Not listed{% elif field == "parent_id" %}Bellhaven Senior Living{% elif site_field %}{{ site[site_field] }}{% endif %}</td>
          <td>{% if differs %}<label><input type="checkbox" name="{{ key }}-use" value="{{ field }}" {% if (typed and field in typed.getlist(key ~ "-use")) or (not typed and (field != "phone" or fix.type == "phone only")) %}checked{% endif %}>Update</label>{% elif ticks and (site_field or field == "parent_id") %}Same{% endif %}</td>
        </tr>
        {% endfor %}
      </table>

      <table>
        <tr><th style="width: 130px">{{ "Also saved" if ticks else "Will be saved" }}</th><th></th></tr>
        {% for field, value in fix.changes.items() if not ticks or field == "note" %}
        <tr><td>{{ labels[field] }}</td><td>{% if field in editable %}<input type="text" name="{{ key }}-{{ field }}" aria-label="{{ labels[field] }}" value="{{ typed[key ~ "-" ~ field] if typed else value }}">{% else %}{{ "Bellhaven Senior Living" if field == "parent_id" else value }}{% endif %}</td></tr>
        {% endfor %}
      </table>
      {% if site %}<p><a href="{{ site.url }}" target="_blank">Open its page on the Bellhaven website</a></p>{% endif %}
    </details>
  </div>
  <div class="buttons">
    <button class="approve" name="approve" value="{{ key }}">Approve</button>
    <button name="reject" value="{{ key }}">Reject</button>
  </div>
</div>
{% endfor %}
</form>

<script>
  // Keep the number on the "Approve selected" button correct, and make "Select all" work
  const picks = [...document.querySelectorAll(".pick")];
  const showCount = () => document.getElementById("count").textContent = picks.filter(p => p.checked).length;
  document.getElementById("all").onchange = event => {
    // Rows hidden by the search are never ticked
    picks.forEach(p => { p.checked = event.target.checked && !p.dataset.check && !p.closest(".row").hidden; });
    showCount();
  };
  picks.forEach(p => p.onchange = showCount);
  showCount();
</script>
{% endif %}

<script>
  // The search bar: show only the rows that contain every word you type
  const box = document.getElementById("search");
  const lines = [...document.querySelectorAll("[data-search]")];
  function search() {
    const words = box.value.toLowerCase().split(" ").filter(word => word);
    lines.forEach(line => {
      line.hidden = !words.every(word => line.dataset.search.includes(word));
      // Untick a row when it's hidden, so you never approve something you can't see
      const pick = line.querySelector(".pick");
      if (line.hidden && pick) pick.checked = false;
    });
    document.getElementById("no-match").hidden = !lines.length || lines.some(line => !line.hidden);
    {% if rows %}
    document.getElementById("kept-search").value = box.value;
    document.getElementById("all").checked = false;
    showCount();
    {% endif %}
  }
  box.oninput = search;
  if (box.value) {
    search();
    // When the last match has been decided, go back to the whole list
    if (lines.every(line => line.hidden)) { box.value = ""; search(); }
  }
</script>
"""


# Every fix that has not been decided yet, with its fingerprint, in the order of the filter
def waiting_fixes():
    decisions = load_decisions()
    decided = list(decisions) + [item.get("leftover") for item in decisions.values()]
    fixes = json.load(open("fixes.json"))
    fixes.sort(key=lambda fix: list(GROUPS).index(fix["type"]))
    return [(fingerprint(fix), fix) for fix in fixes if fingerprint(fix) not in decided]


# Build the page. "types" are the choices ticked in the filter, and none means all.
# After an error, open_keys are the rows to show open, and typed is what you had typed
def show_page(types, open_keys=(), done="", error="", typed=None, search=""):
    waiting = waiting_fixes()

    # The number beside each choice in the filter
    counts = {}
    for group in GROUPS:
        counts[group] = len([row for row in waiting if row[1]["type"] == group])

    # "All" leaves out phone-only fixes, because those are optional
    main = [row for row in waiting if row[1]["type"] != "phone only"]
    rows = [row for row in waiting if row[1]["type"] in types] if types else main
    return render_template_string(PAGE, types=types, rows=rows, counts=counts, to_review=len(main),
                                  decisions=load_decisions(), groups=GROUPS, labels=LABELS,
                                  compare=COMPARE, editable=EDITABLE, menu_open="menu" in request.args, has_ticks=HAS_TICKS,
                                  open_keys=open_keys, typed=typed, done=done, error=error, search=search)


# The main page
@app.route("/")
def home():
    return show_page(request.args.getlist("type"), done=request.args.get("done", ""),
                     search=request.args.get("search", ""))


# Approve one fix: write to the CRM first, then remember the decision
def approve(key, fix, form):
    changes = chosen_changes(key, fix, form)
    account_id = apply_fix(fix, changes)
    # Remember any part you did not take, as the update match.py would suggest tomorrow
    skipped = leftover_changes(fix, changes)
    leftover = {"type": "update", "account": {"account_id": account_id}, "changes": skipped} if skipped else None
    save_decision(fix, "approved", changes, leftover)


# Runs when you click Approve, Reject or Approve selected
@app.route("/decide", methods=["POST"])
def decide():
    form = request.form
    types = form.getlist("type")
    search = form.get("search", "")
    waiting = dict(waiting_fixes())
    order = list(waiting)

    # Reject sends nothing to the CRM. We only remember the decision
    if "reject" in form:
        keys = [form["reject"]]
        for key in keys:
            if key in waiting:
                save_decision(waiting[key], "rejected")
        done = "Rejected. Nothing was sent to the CRM."

    # Approve one row, or every row you ticked
    else:
        keys = [form["approve"]] if "approve" in form else form.getlist("pick")
        saved, problems, failed = 0, [], []
        for key in keys:
            if key not in waiting:
                continue
            try:
                approve(key, waiting[key], form)
                saved = saved + 1
            except Exception as problem:
                # Not remembered as decided, so it stays on the page and you can try again
                problems.append("Not done: " + waiting[key]["name"] + ". " + str(problem))
                failed.append(key)
        done = str(saved) + " approved and saved in the CRM."
        if not keys:
            problems = ["Tick at least one account first."]
        if problems:
            return show_page(types, open_keys=failed, done=done if saved else "",
                             error=" ".join(problems), typed=form, search=search)

    # Go back to the same filter, at the next fix that is still waiting
    left = dict(waiting_fixes())
    after = order[order.index(keys[-1]) + 1:] if keys[-1] in order else []
    next_key = next((key for key in after if key in left), None)
    return redirect(url_for("home", type=types, done=done, search=search or None, _anchor=next_key))


# Start the page at http://127.0.0.1:5050, visible only on this computer
if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050)
